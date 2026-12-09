# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from __future__ import annotations

import logging
import re
import uuid
from typing import Iterable

from django_redis import get_redis_connection

from plane.db.models import User

logger = logging.getLogger(__name__)

SYNC_TTL_SECONDS = 7 * 24 * 60 * 60

_PROJECT_PATH_RE = re.compile(
    r"^/api/(?:v1/)?workspaces/(?P<slug>[^/]+)/projects/(?P<project_id>[0-9a-fA-F-]{36})(?:/(?P<rest>.*))?$"
)
_WORKSPACE_PATH_RE = re.compile(r"^/api/(?:v1/)?workspaces/(?P<slug>[^/]+)(?:/(?P<rest>.*))?$")
_ISSUE_ENTITY_RE = re.compile(r"^(?:issues|work-items|archived-issues)/(?P<issue_id>[0-9a-fA-F-]{36})(?:/|$)")
_ISSUE_REST_RE = re.compile(
    r"^(?:issues|work-items|archived-issues|draft-issues|bulk-delete-issues|bulk-archive-issues|bulk-update-issues|issue-sequence|issue-dates|inbox-issues|intake-issues|intake-work-items)(?:/|$)"
)
_CYCLE_MODULE_REST_RE = re.compile(r"^(?:cycles|modules)(?:/|$)")
_CYCLE_MODULE_ISSUES_RE = re.compile(r"(?:cycle-issues|module-issues|transfer-issues|/issues(?:/|$))")
_PROJECT_META_REST_RE = re.compile(
    r"^(?:states|labels|issue-labels|bulk-create-labels|members|project-members|views|project-views|estimates|project-estimates|archived-cycles|archived-modules|issue-types|issue-properties)(?:/|$)"
)
_WORKSPACE_META_REST_RE = re.compile(
    r"^(?:projects|members|invitations|workspace-views|labels|states|cycles|modules|draft-issues|quick-links|stickies|favorites)(?:/|$)"
)


def ws_meta_key(slug: str) -> str:
    return f"sync:ws:{slug}:meta"


def proj_issues_key(project_id: str) -> str:
    return f"sync:proj:{project_id}:issues"


def proj_meta_key(project_id: str) -> str:
    return f"sync:proj:{project_id}:meta"


def issue_key(issue_id: str) -> str:
    return f"sync:issue:{issue_id}"


def user_notif_key(user_id: str) -> str:
    return f"sync:user:{user_id}:notif"


def _normalize_uuid(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def _get_redis():
    return get_redis_connection("default")


def bump_sync_keys(keys: Iterable[str]) -> None:
    unique_keys = list(dict.fromkeys(k for k in keys if k))
    if not unique_keys:
        return
    try:
        ri = _get_redis()
        pipe = ri.pipeline(transaction=False)
        for key in unique_keys:
            pipe.incr(key)
            pipe.expire(key, SYNC_TTL_SECONDS)
        pipe.execute()
    except Exception:
        logger.warning("Failed to bump sync-state keys in Redis", exc_info=True)


def bump_user_notif(user_ids: Iterable[object]) -> None:
    keys = [user_notif_key(str(uid)) for uid in user_ids if uid]
    if keys:
        bump_sync_keys(keys)


def bump_user_notif_by_emails(emails: Iterable[str]) -> None:
    normalized = sorted({email.strip().lower() for email in emails if isinstance(email, str) and email.strip()})
    if not normalized:
        return
    try:
        user_ids = User.objects.filter(email__in=normalized).values_list("id", flat=True)
        bump_user_notif(user_ids)
    except Exception:
        logger.warning("Failed to resolve user IDs for notification sync bump", exc_info=True)


def keys_for_mutation_path(path: str) -> list[str]:
    if not path:
        return []

    project_match = _PROJECT_PATH_RE.match(path)
    if project_match:
        slug = project_match.group("slug")
        project_id = project_match.group("project_id").lower()
        rest = (project_match.group("rest") or "").lstrip("/")

        if not rest:
            return [ws_meta_key(slug), proj_meta_key(project_id)]

        keys: list[str] = []
        if _ISSUE_REST_RE.match(rest):
            keys.append(proj_issues_key(project_id))
            issue_match = _ISSUE_ENTITY_RE.match(rest)
            if issue_match:
                keys.append(issue_key(issue_match.group("issue_id").lower()))
            return keys

        if _CYCLE_MODULE_REST_RE.match(rest):
            keys.append(proj_meta_key(project_id))
            if _CYCLE_MODULE_ISSUES_RE.search(rest):
                keys.append(proj_issues_key(project_id))
            return keys

        if _PROJECT_META_REST_RE.match(rest):
            keys.append(proj_meta_key(project_id))
            return keys

        return keys

    workspace_match = _WORKSPACE_PATH_RE.match(path)
    if workspace_match:
        slug = workspace_match.group("slug")
        rest = (workspace_match.group("rest") or "").lstrip("/")
        if not rest or _WORKSPACE_META_REST_RE.match(rest):
            return [ws_meta_key(slug)]

    return []


def get_sync_state(
    workspace_slug: str,
    user_id: str,
    project_id: str | None = None,
    issue_id: str | None = None,
) -> dict[str, int]:
    items: list[tuple[str, str]] = [
        ("ws_meta", ws_meta_key(workspace_slug)),
        ("user_notif", user_notif_key(str(user_id))),
    ]

    normalized_pid = _normalize_uuid(project_id)
    if normalized_pid:
        items.append(("proj_issues", proj_issues_key(normalized_pid)))
        items.append(("proj_meta", proj_meta_key(normalized_pid)))

    normalized_iid = _normalize_uuid(issue_id)
    if normalized_iid:
        items.append(("issue", issue_key(normalized_iid)))

    try:
        ri = _get_redis()
        values = ri.mget([redis_key for _, redis_key in items])
    except Exception:
        logger.warning("Failed to read sync-state from Redis", exc_info=True)
        return {field: 0 for field, _ in items}

    return {field: int(val) if val is not None else 0 for (field, _), val in zip(items, values)}
