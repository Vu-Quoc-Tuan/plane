# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings

from plane.db.models import User, UserNotificationPreference
from plane.utils.netchat import (
    NetchatDmClient,
    NetchatNonRetryableError,
    NetchatRetryableError,
    build_issue_dm_message,
    is_netchat_enabled,
)

logger = logging.getLogger("plane.worker")

_EVENT_PRIORITY = {
    "mention": 3,
    "assign": 2,
    "comment": 1,
}

# Maps a NetChat event kind to the per-user preference field that gates it.
_EVENT_PREFERENCE_FIELD = {
    "mention": "netchat_mention",
    "assign": "netchat_assign",
    "comment": "netchat_comment",
    "invite": "netchat_invite",
}


def _is_pref_allowed(pref, event_kind: str) -> bool:
    field = _EVENT_PREFERENCE_FIELD.get(event_kind)
    if not field or pref is None:
        return True
    if not getattr(pref, "netchat_enabled", True):
        return False
    return bool(getattr(pref, field, True))


def is_netchat_allowed_for_user(user_id, event_kind: str) -> bool:
    """Per-user NetChat opt-out. Missing preference row defaults to ON."""
    if not user_id:
        return True
    if event_kind not in _EVENT_PREFERENCE_FIELD:
        return True
    try:
        pref = (
            UserNotificationPreference.objects.filter(
                user_id=user_id, workspace__isnull=True, project__isnull=True
            )
            .order_by("-created_at")
            .first()
        )
        return _is_pref_allowed(pref, event_kind)
    except Exception:
        logger.warning("NetChat preference lookup failed for user=%s", user_id, exc_info=True)
        return True


def is_netchat_allowed_for_email(email: str, event_kind: str) -> bool:
    """Same check by email (invitees may not be Plane users yet — default ON)."""
    if not email:
        return True
    try:
        user = User.objects.filter(email__iexact=email.strip()).only("id").first()
    except Exception:
        return True
    if user is None:
        return True
    return is_netchat_allowed_for_user(user.id, event_kind)


@shared_task(
    bind=True,
    rate_limit=settings.NETCHAT_RATE_LIMIT,
    autoretry_for=(NetchatRetryableError,),
    retry_backoff=30,
    max_retries=2,
    retry_jitter=True,
)
def send_netchat_dm_task(self, recipient: str, message: str) -> bool:
    if not is_netchat_enabled():
        return False
    try:
        return NetchatDmClient().send_dm(recipient=recipient, message=message)
    except NetchatNonRetryableError as exc:
        logger.warning("NetChat DM skipped (non-retryable): %s", exc)
        return False


def _classify_notification(notification) -> tuple[str | None, str]:
    data = notification.data or {}
    activity = data.get("issue_activity") or {}

    if notification.sender == "in_app:issue_activities:mentioned":
        return "mention", ""

    if (
        activity.get("field") == "assignees"
        and activity.get("new_identifier")
        and str(activity.get("new_identifier")) == str(notification.receiver_id)
    ):
        return "assign", ""

    if activity.get("field") == "comment" and activity.get("verb") == "created":
        comment_text = str(activity.get("issue_comment") or "")
        return "comment", comment_text

    return None, ""


def _resolve_issue_url(issue_data: dict, workspace_slug: str) -> str:
    base_url = (getattr(settings, "WEB_URL", None) or getattr(settings, "APP_BASE_URL", None) or "").strip().rstrip("/")
    identifier = issue_data.get("identifier")
    sequence_id = issue_data.get("sequence_id")
    if not base_url or not workspace_slug or not identifier or sequence_id is None:
        return ""
    return f"{base_url}/{workspace_slug}/browse/{identifier}-{sequence_id}/"


def dispatch_issue_notifications_to_netchat(bulk_notifications, actor_id) -> None:
    if not is_netchat_enabled() or not bulk_notifications:
        return

    try:
        candidates: list[tuple[str, str, str, str, dict, str]] = []
        receiver_ids: set[str] = set()

        for notification in bulk_notifications:
            receiver_id = getattr(notification, "receiver_id", None)
            if not receiver_id:
                continue
            receiver_str = str(receiver_id)
            if actor_id and receiver_str == str(actor_id):
                continue

            event_kind, comment_text = _classify_notification(notification)
            if not event_kind:
                continue

            entity_str = str(getattr(notification, "entity_identifier", "") or "")
            data = notification.data or {}
            issue_data = data.get("issue") or {}
            workspace_slug = str(issue_data.get("workspace_slug") or getattr(notification.workspace, "slug", "") or "")
            candidates.append((receiver_str, entity_str, event_kind, comment_text, issue_data, workspace_slug))
            receiver_ids.add(receiver_str)

        if not candidates:
            return

        prefs_by_user: dict[str, UserNotificationPreference] = {}
        try:
            for pref in UserNotificationPreference.objects.filter(
                user_id__in=receiver_ids, workspace__isnull=True, project__isnull=True
            ).order_by("-created_at"):
                prefs_by_user.setdefault(str(pref.user_id), pref)
        except Exception:
            logger.warning("NetChat preference bulk lookup failed", exc_info=True)

        deduped: dict[tuple[str, str], dict] = {}
        user_ids: set[str] = set()
        if actor_id:
            user_ids.add(str(actor_id))

        # Gate by per-user preferences before deduplicating so disabling a higher-priority
        # event (e.g. mention) still falls back to an enabled lower-priority event (e.g. comment).
        for receiver_str, entity_str, event_kind, comment_text, issue_data, workspace_slug in candidates:
            if not _is_pref_allowed(prefs_by_user.get(receiver_str), event_kind):
                logger.info(
                    "NetChat DM skipped (user preference off) for receiver=%s event=%s",
                    receiver_str,
                    event_kind,
                )
                continue

            key = (receiver_str, entity_str)
            existing = deduped.get(key)
            if existing is None or _EVENT_PRIORITY[event_kind] > _EVENT_PRIORITY[existing["event_kind"]]:
                resolved_comment = comment_text or (existing["comment_text"] if existing else "")
                deduped[key] = {
                    "receiver_id": receiver_str,
                    "event_kind": event_kind,
                    "comment_text": resolved_comment,
                    "issue_data": issue_data,
                    "workspace_slug": workspace_slug,
                }
                user_ids.add(receiver_str)
            elif comment_text and not existing["comment_text"]:
                existing["comment_text"] = comment_text

        if not deduped:
            return

        users_by_id = {
            str(u.id): u
            for u in User.objects.filter(id__in=user_ids).only("id", "email", "first_name", "display_name")
        }
        actor = users_by_id.get(str(actor_id)) if actor_id else None
        actor_name = (
            (actor.first_name or actor.display_name or actor.email)
            if actor
            else "Một thành viên"
        )

        for item in deduped.values():
            receiver = users_by_id.get(item["receiver_id"])
            if not receiver or not receiver.email:
                continue
            issue_data = item["issue_data"]
            identifier = str(issue_data.get("identifier") or "")
            sequence_id = issue_data.get("sequence_id")
            issue_key = f"{identifier}-{sequence_id}" if identifier and sequence_id is not None else identifier
            issue_name = str(issue_data.get("name") or "")
            issue_url = _resolve_issue_url(issue_data, item["workspace_slug"])

            message = build_issue_dm_message(
                event_kind=item["event_kind"],
                actor_name=actor_name,
                issue_key=issue_key,
                issue_name=issue_name,
                comment_text=item["comment_text"],
                issue_url=issue_url,
            )
            send_netchat_dm_task.delay(receiver.email, message)
    except Exception:
        logger.warning("Failed to dispatch issue notifications to NetChat", exc_info=True)
