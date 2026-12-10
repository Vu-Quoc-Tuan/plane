# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from __future__ import annotations

import hashlib
import logging
from urllib.parse import quote

import requests
from django.conf import settings
from django_redis import get_redis_connection

logger = logging.getLogger("plane.worker")

BOT_ID_TTL_SECONDS = 24 * 60 * 60
USER_ID_TTL_SECONDS = 24 * 60 * 60
DM_CHANNEL_TTL_SECONDS = 7 * 24 * 60 * 60
MAX_COMMENT_SNIPPET_LENGTH = 240


class NetchatRetryableError(Exception):
    """Transient transport or 5xx error eligible for Celery retry."""


class NetchatNonRetryableError(Exception):
    """Client/auth/rate-limit error (400/401/403/429) that must not be auto-retried."""


def is_netchat_enabled() -> bool:
    return bool(
        getattr(settings, "NETCHAT_BOT_BASE_URL", "").strip()
        and getattr(settings, "NETCHAT_BOT_TOKEN", "").strip()
    )


def _token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


def _get_redis():
    return get_redis_connection("default")


def _cache_get(key: str) -> str | None:
    try:
        val = _get_redis().get(key)
        if val is None:
            return None
        return val.decode("utf-8") if isinstance(val, bytes) else str(val)
    except Exception:
        logger.warning("NetChat Redis read failed for key=%s", key, exc_info=True)
        return None


def _cache_set(key: str, value: str, ttl: int) -> None:
    try:
        _get_redis().setex(key, ttl, value)
    except Exception:
        logger.warning("NetChat Redis write failed for key=%s", key, exc_info=True)


def _cache_delete(*keys: str) -> None:
    non_empty = [k for k in keys if k]
    if not non_empty:
        return
    try:
        _get_redis().delete(*non_empty)
    except Exception:
        logger.warning("NetChat Redis delete failed for keys=%s", non_empty, exc_info=True)


class NetchatDmClient:
    """Thin Mattermost-v4-compatible client for sending NetChat DMs via BMS."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        user_endpoint: str | None = None,
        channel_endpoint: str | None = None,
        message_endpoint: str | None = None,
        timeout: int | None = None,
    ) -> None:
        raw_base = base_url if base_url is not None else getattr(settings, "NETCHAT_BOT_BASE_URL", "")
        raw_token = token if token is not None else getattr(settings, "NETCHAT_BOT_TOKEN", "")
        raw_user_ep = (
            user_endpoint
            if user_endpoint is not None
            else getattr(settings, "NETCHAT_USER_ENDPOINT", "/api/v4/users")
        )
        raw_chan_ep = (
            channel_endpoint
            if channel_endpoint is not None
            else getattr(settings, "NETCHAT_CHANNEL_ENDPOINT", "/api/v4/channels")
        )
        raw_msg_ep = (
            message_endpoint
            if message_endpoint is not None
            else getattr(settings, "NETCHAT_MESSAGE_ENDPOINT", "/api/v4/posts")
        )
        self.base_url = raw_base.strip().rstrip("/")
        self.token = raw_token.strip()
        self.user_endpoint = raw_user_ep.strip()
        self.channel_endpoint = raw_chan_ep.strip()
        self.message_endpoint = raw_msg_ep.strip()
        self.timeout = timeout if timeout is not None else getattr(settings, "NETCHAT_TIMEOUT_SECONDS", 20)

    def _bot_cache_key(self) -> str:
        return f"netchat:bot_id:{_token_fingerprint(self.token)}"

    @staticmethod
    def _user_cache_key(recipient: str) -> str:
        return f"netchat:uid:{recipient.strip().lower()}"

    @staticmethod
    def _dm_cache_key(bot_id: str, user_id: str) -> str:
        return f"netchat:dm:{bot_id}:{user_id}"

    def _url(self, endpoint: str, suffix: str = "") -> str:
        clean_ep = "/" + endpoint.strip("/") if endpoint.strip("/") else ""
        clean_suffix = ("/" + suffix.lstrip("/")) if suffix else ""
        return f"{self.base_url}{clean_ep}{clean_suffix}"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "User-Agent": "Plane-NetChat-Bot/1.0",
        }

    def _request(self, method: str, url: str, json_body=None) -> requests.Response:
        try:
            response = requests.request(
                method,
                url,
                headers=self._headers(),
                json=json_body,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise NetchatRetryableError(f"NetChat transport error on {method} {url}: {exc}") from exc

        if response.status_code >= 500:
            raise NetchatRetryableError(f"NetChat server error {response.status_code} on {method} {url}")

        if response.status_code == 401:
            _cache_delete(self._bot_cache_key())
            logger.warning("NetChat returned 401 Unauthorized on %s %s", method, url)
            raise NetchatNonRetryableError("NetChat unauthorized (401)")

        if response.status_code in {400, 403, 429}:
            logger.warning("NetChat returned %s on %s %s", response.status_code, method, url)
            raise NetchatNonRetryableError(f"NetChat rejected request with status {response.status_code}")

        return response

    @staticmethod
    def _extract_id(response: requests.Response, context: str) -> str:
        try:
            payload = response.json()
        except ValueError as exc:
            raise NetchatNonRetryableError(f"Invalid JSON from NetChat ({context})") from exc
        entity_id = payload.get("id") if isinstance(payload, dict) else None
        if not entity_id:
            raise NetchatNonRetryableError(f"Missing 'id' in NetChat response ({context})")
        return str(entity_id)

    def get_bot_id(self, force_refresh: bool = False) -> str:
        cache_key = self._bot_cache_key()
        if not force_refresh:
            cached = _cache_get(cache_key)
            if cached:
                return cached

        resp = self._request("GET", self._url(self.user_endpoint, "me"))
        if resp.status_code == 404 or not (200 <= resp.status_code < 300):
            raise NetchatNonRetryableError(f"Unexpected status {resp.status_code} fetching bot /me")

        bot_id = self._extract_id(resp, "bot /me")
        _cache_set(cache_key, bot_id, BOT_ID_TTL_SECONDS)
        return bot_id

    def get_user_id(self, recipient: str, force_refresh: bool = False) -> str | None:
        normalized = recipient.strip()
        if not normalized:
            return None

        cache_key = self._user_cache_key(normalized)
        if not force_refresh:
            cached = _cache_get(cache_key)
            if cached:
                return cached

        if "@" in normalized:
            email_lower = normalized.lower()
            url = self._url(self.user_endpoint, f"email/{quote(email_lower, safe='')}")
        else:
            url = self._url(self.user_endpoint, f"username/{quote(normalized, safe='')}")

        resp = self._request("GET", url)
        if resp.status_code == 404:
            _cache_delete(cache_key)
            logger.info("NetChat user not found (404) for recipient=%s", normalized)
            return None

        if not (200 <= resp.status_code < 300):
            raise NetchatNonRetryableError(f"Unexpected status {resp.status_code} resolving NetChat user")

        user_id = self._extract_id(resp, "user lookup")
        _cache_set(cache_key, user_id, USER_ID_TTL_SECONDS)
        return user_id

    def get_dm_channel_id(self, bot_id: str, user_id: str, force_refresh: bool = False) -> str | None:
        cache_key = self._dm_cache_key(bot_id, user_id)
        if not force_refresh:
            cached = _cache_get(cache_key)
            if cached:
                return cached

        resp = self._request(
            "POST",
            self._url(self.channel_endpoint, "direct"),
            json_body=[bot_id, user_id],
        )
        if resp.status_code == 404:
            _cache_delete(cache_key)
            logger.warning("NetChat returned 404 creating direct channel for bot=%s user=%s", bot_id, user_id)
            return None

        if not (200 <= resp.status_code < 300):
            raise NetchatNonRetryableError(f"Unexpected status {resp.status_code} creating direct channel")

        channel_id = self._extract_id(resp, "direct channel")
        _cache_set(cache_key, channel_id, DM_CHANNEL_TTL_SECONDS)
        return channel_id

    def send_dm(self, recipient: str, message: str) -> bool:
        if not self.base_url or not self.token:
            return False
        recipient_clean = (recipient or "").strip()
        message_clean = (message or "").strip()
        if not recipient_clean or not message_clean:
            return False

        user_cache_key = self._user_cache_key(recipient_clean)
        bot_cache_key = self._bot_cache_key()

        for attempt in range(2):
            force_refresh = attempt > 0
            bot_id = self.get_bot_id(force_refresh=force_refresh)
            user_id = self.get_user_id(recipient_clean, force_refresh=force_refresh)
            if not user_id:
                return False

            dm_cache_key = self._dm_cache_key(bot_id, user_id)
            channel_id = self.get_dm_channel_id(bot_id, user_id, force_refresh=force_refresh)
            if not channel_id:
                _cache_delete(bot_cache_key, user_cache_key, dm_cache_key)
                if attempt == 0:
                    continue
                return False

            resp = self._request(
                "POST",
                self._url(self.message_endpoint),
                json_body={
                    "channel_id": channel_id,
                    "message": message_clean,
                    "file_ids": [],
                    "props": {},
                },
            )
            if 200 <= resp.status_code < 300:
                return True

            if resp.status_code == 404:
                _cache_delete(bot_cache_key, user_cache_key, dm_cache_key)
                if attempt == 0:
                    continue
                logger.warning("NetChat DM post failed with 404 after cache refresh for recipient=%s", recipient_clean)
                return False

            logger.warning(
                "Unexpected status %s sending NetChat DM for recipient=%s",
                resp.status_code,
                recipient_clean,
            )
            return False

        return False


def _truncate_snippet(text: str, max_length: int = MAX_COMMENT_SNIPPET_LENGTH) -> str:
    collapsed = " ".join((text or "").split())
    if len(collapsed) <= max_length:
        return collapsed
    return collapsed[: max_length - 3].rstrip() + "..."


def build_issue_dm_message(
    event_kind: str,
    actor_name: str,
    issue_key: str,
    issue_name: str,
    comment_text: str = "",
    issue_url: str = "",
) -> str:
    actor = actor_name or "Một thành viên"
    title = f"{issue_key}: {issue_name}" if issue_key else issue_name

    if event_kind == "mention":
        lines = [f"**{actor}** đã nhắc đến bạn trong **{title}**"]
    elif event_kind == "assign":
        lines = [f"**{actor}** đã giao cho bạn công việc **{title}**"]
    elif event_kind == "comment":
        lines = [f"**{actor}** đã bình luận trong **{title}**"]
    else:
        lines = [f"**{actor}** đã cập nhật **{title}**"]

    snippet = _truncate_snippet(comment_text)
    if snippet:
        lines.append(f"> {snippet}")
    if issue_url:
        lines.append(f"Xem chi tiết: {issue_url}")
    return "\n".join(lines)


def build_workspace_invite_dm_message(inviter_name: str, workspace_name: str, invite_url: str) -> str:
    inviter = inviter_name or "Quản trị viên"
    msg = f"**{inviter}** đã mời bạn tham gia workspace **{workspace_name}** trên Plane."
    if invite_url:
        msg = f"{msg}\nMở lời mời: {invite_url}"
    return msg
