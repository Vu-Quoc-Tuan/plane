# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
import requests
from django_redis import get_redis_connection

from plane.bgtasks.netchat_task import dispatch_issue_notifications_to_netchat, send_netchat_dm_task
from plane.bgtasks.workspace_invitation_task import workspace_invitation
from plane.db.models import Notification, Project, WorkspaceMemberInvite
from plane.tests.factories import UserFactory
from plane.utils.netchat import NetchatDmClient, NetchatNonRetryableError, NetchatRetryableError

pytestmark = pytest.mark.unit


class _DummyResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture
def netchat_settings(settings):
    settings.NETCHAT_BOT_BASE_URL = "https://bot-netchat.viettel.vn"
    settings.NETCHAT_BOT_TOKEN = "test-bot-token-123"
    settings.NETCHAT_USER_ENDPOINT = "/api/v4/users"
    settings.NETCHAT_CHANNEL_ENDPOINT = "/api/v4/channels"
    settings.NETCHAT_MESSAGE_ENDPOINT = "/api/v4/posts"
    settings.NETCHAT_TIMEOUT_SECONDS = 20
    settings.WEB_URL = "https://plane.internal"
    return settings


@pytest.fixture(autouse=True)
def _clean_netchat_redis():
    ri = get_redis_connection("default")
    keys = ri.keys("netchat:*")
    if keys:
        ri.delete(*keys)
    yield
    keys = ri.keys("netchat:*")
    if keys:
        ri.delete(*keys)


class TestNetchatDmClient:
    def test_disabled_when_token_empty(self, settings):
        settings.NETCHAT_BOT_BASE_URL = "https://bot-netchat.viettel.vn"
        settings.NETCHAT_BOT_TOKEN = ""

        with patch("plane.utils.netchat.requests.request") as mock_req:
            assert send_netchat_dm_task("alice@viettel.vn", "hello") is False
            mock_req.assert_not_called()

    def test_four_step_flow_and_redis_cache(self, netchat_settings):
        calls = []

        def fake_request(method, url, headers=None, json=None, timeout=None):
            calls.append((method, url, json, timeout, headers["Authorization"]))
            if url.endswith("/api/v4/users/me"):
                return _DummyResponse(200, {"id": "bot-1"})
            if url.endswith("/api/v4/users/email/alice%40viettel.vn"):
                return _DummyResponse(200, {"id": "user-1"})
            if url.endswith("/api/v4/channels/direct"):
                assert json == ["bot-1", "user-1"]
                return _DummyResponse(201, {"id": "dm-chan-1"})
            if url.endswith("/api/v4/posts"):
                return _DummyResponse(201, {"id": "post-1"})
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("plane.utils.netchat.requests.request", side_effect=fake_request):
            client = NetchatDmClient()
            assert client.send_dm("Alice@viettel.vn", "First msg") is True
            assert len(calls) == 4
            assert calls[0][4] == "Bearer test-bot-token-123"
            assert calls[0][3] == 20

            calls.clear()
            assert client.send_dm("alice@viettel.vn", "Second msg") is True
            assert len(calls) == 1
            assert calls[0][1].endswith("/api/v4/posts")
            assert calls[0][2]["channel_id"] == "dm-chan-1"

    def test_username_lookup_without_at_sign(self, netchat_settings):
        seen_urls = []

        def fake_request(method, url, headers=None, json=None, timeout=None):
            seen_urls.append(url)
            if url.endswith("/users/me"):
                return _DummyResponse(200, {"id": "bot-1"})
            if url.endswith("/users/username/tuanvq"):
                return _DummyResponse(200, {"id": "user-2"})
            if url.endswith("/channels/direct"):
                return _DummyResponse(201, {"id": "dm-2"})
            return _DummyResponse(201, {"id": "post-2"})

        with patch("plane.utils.netchat.requests.request", side_effect=fake_request):
            assert NetchatDmClient().send_dm("tuanvq", "Ping") is True

        assert "https://bot-netchat.viettel.vn/api/v4/users/username/tuanvq" in seen_urls

    def test_email_404_skips_without_username_fallback(self, netchat_settings):
        seen_urls = []

        def fake_request(method, url, headers=None, json=None, timeout=None):
            seen_urls.append(url)
            if url.endswith("/users/me"):
                return _DummyResponse(200, {"id": "bot-1"})
            if "/users/email/" in url:
                return _DummyResponse(404, {"message": "Not found"})
            raise AssertionError(f"Should not call fallback/channel endpoint: {url}")

        with patch("plane.utils.netchat.requests.request", side_effect=fake_request):
            assert NetchatDmClient().send_dm("missing@viettel.vn", "Hello") is False

        assert not any("/username/" in u or "/channels/" in u or "/posts" in u for u in seen_urls)

    def test_stale_dm_404_refreshes_cache_once_and_does_not_loop(self, netchat_settings):
        client = NetchatDmClient()
        ri = get_redis_connection("default")
        ri.set(client._bot_cache_key(), "bot-1")
        ri.set(client._user_cache_key("alice@viettel.vn"), "user-1")
        ri.set(client._dm_cache_key("bot-1", "user-1"), "stale-dm")

        post_attempts = []

        def fake_request(method, url, headers=None, json=None, timeout=None):
            if url.endswith("/posts"):
                post_attempts.append(json["channel_id"])
                if json["channel_id"] == "stale-dm":
                    return _DummyResponse(404, {})
                return _DummyResponse(201, {"id": "post-ok"})
            if url.endswith("/users/me"):
                return _DummyResponse(200, {"id": "bot-1"})
            if "/users/email/" in url:
                return _DummyResponse(200, {"id": "user-1"})
            if url.endswith("/channels/direct"):
                return _DummyResponse(201, {"id": "fresh-dm"})
            raise AssertionError(url)

        with patch("plane.utils.netchat.requests.request", side_effect=fake_request):
            assert client.send_dm("alice@viettel.vn", "After refresh") is True
            assert post_attempts == ["stale-dm", "fresh-dm"]

        post_attempts.clear()

        def always_404_post(method, url, headers=None, json=None, timeout=None):
            if url.endswith("/posts"):
                post_attempts.append(json["channel_id"])
                return _DummyResponse(404, {})
            if url.endswith("/users/me"):
                return _DummyResponse(200, {"id": "bot-1"})
            if "/users/email/" in url:
                return _DummyResponse(200, {"id": "user-1"})
            if url.endswith("/channels/direct"):
                return _DummyResponse(201, {"id": "fresh-dm"})
            raise AssertionError(url)

        with patch("plane.utils.netchat.requests.request", side_effect=always_404_post):
            assert client.send_dm("alice@viettel.vn", "Still 404") is False
            assert len(post_attempts) == 2

    @pytest.mark.parametrize("status_code", [401, 403, 429])
    def test_non_retryable_status_evicts_on_401_and_skips_task_retry(self, netchat_settings, status_code):
        client = NetchatDmClient()
        ri = get_redis_connection("default")
        ri.set(client._bot_cache_key(), "cached-bot")
        ri.set(client._user_cache_key("alice@viettel.vn"), "user-1")
        ri.set(client._dm_cache_key("cached-bot", "user-1"), "dm-1")

        with patch(
            "plane.utils.netchat.requests.request",
            return_value=_DummyResponse(status_code, {"message": "rejected"}),
        ):
            with pytest.raises(NetchatNonRetryableError):
                client.send_dm("alice@viettel.vn", "Blocked")

            if status_code == 401:
                assert ri.get(client._bot_cache_key()) is None

            assert send_netchat_dm_task("alice@viettel.vn", "Blocked") is False

    def test_retryable_errors_raise_retryable_exception(self, netchat_settings):
        client = NetchatDmClient()
        ri = get_redis_connection("default")
        ri.set(client._bot_cache_key(), "bot-1")
        ri.set(client._user_cache_key("alice@viettel.vn"), "user-1")
        ri.set(client._dm_cache_key("bot-1", "user-1"), "dm-1")

        with patch("plane.utils.netchat.requests.request", return_value=_DummyResponse(502, {})):
            with pytest.raises(NetchatRetryableError):
                client.send_dm("alice@viettel.vn", "Server error")

        with patch("plane.utils.netchat.requests.request", side_effect=requests.Timeout("timed out")):
            with pytest.raises(NetchatRetryableError):
                client.send_dm("alice@viettel.vn", "Timeout")


@pytest.mark.django_db
class TestNetchatDispatchHooks:
    def test_dispatch_issue_notifications_filters_and_deduplicates(self, netchat_settings, workspace):
        actor = UserFactory(email="actor@viettel.vn", first_name="An")
        assignee = UserFactory(email="assignee@viettel.vn")
        commenter_watch = UserFactory(email="watcher@viettel.vn")
        project = Project.objects.create(name="NetChat", identifier="NC", workspace=workspace)
        issue_id = uuid.uuid4()

        base_issue = {
            "id": str(issue_id),
            "name": "Fix Gateway Timeout",
            "identifier": "NC",
            "sequence_id": 7,
            "workspace_slug": workspace.slug,
        }

        notifs = [
            # Self notification -> skipped
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:mentioned",
                triggered_by=actor,
                receiver=actor,
                entity_identifier=issue_id,
                entity_name="issue",
                data={"issue": base_issue, "issue_activity": {"field": "description", "verb": "updated"}},
            ),
            # Assign only targets new_identifier == receiver_id (skip other watcher & removed assignee)
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:assigned",
                triggered_by=actor,
                receiver=assignee,
                entity_identifier=issue_id,
                entity_name="issue",
                data={
                    "issue": base_issue,
                    "issue_activity": {"field": "assignees", "verb": "updated", "new_identifier": str(assignee.id)},
                },
            ),
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:subscribed",
                triggered_by=actor,
                receiver=commenter_watch,
                entity_identifier=issue_id,
                entity_name="issue",
                data={
                    "issue": base_issue,
                    "issue_activity": {"field": "assignees", "verb": "updated", "new_identifier": str(assignee.id)},
                },
            ),
            # Priority change -> skipped
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:subscribed",
                triggered_by=actor,
                receiver=commenter_watch,
                entity_identifier=issue_id,
                entity_name="issue",
                data={"issue": base_issue, "issue_activity": {"field": "priority", "verb": "updated"}},
            ),
            # Updated comment -> skipped; created comment + mention for same watcher -> deduped to 1 mention DM
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:subscribed",
                triggered_by=actor,
                receiver=commenter_watch,
                entity_identifier=issue_id,
                entity_name="issue",
                data={
                    "issue": base_issue,
                    "issue_activity": {"field": "comment", "verb": "updated", "issue_comment": "edited"},
                },
            ),
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:subscribed",
                triggered_by=actor,
                receiver=commenter_watch,
                entity_identifier=issue_id,
                entity_name="issue",
                data={
                    "issue": base_issue,
                    "issue_activity": {"field": "comment", "verb": "created", "issue_comment": "Please check logs"},
                },
            ),
            Notification(
                workspace=workspace,
                project=project,
                sender="in_app:issue_activities:mentioned",
                triggered_by=actor,
                receiver=commenter_watch,
                entity_identifier=issue_id,
                entity_name="issue",
                data={"issue": base_issue, "issue_activity": {"field": "comment", "verb": "created"}},
            ),
        ]

        with patch("plane.bgtasks.netchat_task.send_netchat_dm_task.delay") as mock_delay:
            dispatch_issue_notifications_to_netchat(notifs, str(actor.id))

        assert mock_delay.call_count == 2
        sent = {call.args[0]: call.args[1] for call in mock_delay.call_args_list}

        assert "đã giao cho bạn công việc **NC-7: Fix Gateway Timeout**" in sent["assignee@viettel.vn"]
        assert "https://plane.internal/test-workspace/browse/NC-7/" in sent["assignee@viettel.vn"]

        assert "đã nhắc đến bạn trong **NC-7: Fix Gateway Timeout**" in sent["watcher@viettel.vn"]
        assert "> Please check logs" in sent["watcher@viettel.vn"]

    def test_workspace_invitation_sends_netchat_even_if_smtp_fails(self, netchat_settings, workspace, create_user):
        invite = WorkspaceMemberInvite.objects.create(
            workspace=workspace,
            email="newbie@viettel.vn",
            token="invite-tok-1",
            role=15,
        )

        with (
            patch("plane.bgtasks.workspace_invitation_task.get_connection", side_effect=RuntimeError("no smtp")),
            patch("plane.bgtasks.workspace_invitation_task.send_netchat_dm_task.delay") as mock_delay,
        ):
            workspace_invitation(
                email=invite.email,
                workspace_id=str(workspace.id),
                token=invite.token,
                current_site="https://plane.internal",
                inviter=create_user.email,
            )

        mock_delay.assert_called_once()
        recipient, msg = mock_delay.call_args.args
        assert recipient == "newbie@viettel.vn"
        assert workspace.name in msg
        assert f"https://plane.internal/workspace-invitations/?invitation_id={invite.id}" in msg
