# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django_redis import get_redis_connection
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import Project, User
from plane.middleware.sync_state import SyncStateMiddleware
from plane.tests.factories import UserFactory
from plane.utils.sync_state import (
    bump_sync_keys,
    bump_user_notif_by_emails,
    get_sync_state,
    issue_key,
    keys_for_mutation_path,
    proj_issues_key,
    proj_meta_key,
    user_notif_key,
    ws_meta_key,
)


@pytest.mark.unit
class TestKeysForMutationPath:
    def test_project_and_issue_paths(self):
        pid = str(uuid.uuid4())
        iid = str(uuid.uuid4())

        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/") == [
            ws_meta_key("team-a"),
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/issues/") == [
            proj_issues_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/issues/{iid}/") == [
            proj_issues_key(pid),
            issue_key(iid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/issues/{iid}/comments/") == [
            proj_issues_key(pid),
            issue_key(iid),
        ]
        assert keys_for_mutation_path(f"/api/v1/workspaces/team-a/projects/{pid}/work-items/{iid}/sub-issues/") == [
            proj_issues_key(pid),
            issue_key(iid),
        ]

    def test_cycle_module_and_meta_paths(self):
        pid = str(uuid.uuid4())
        cid = str(uuid.uuid4())

        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/cycles/{cid}/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/cycles/{cid}/cycle-issues/") == [
            proj_meta_key(pid),
            proj_issues_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/modules/{cid}/module-issues/") == [
            proj_meta_key(pid),
            proj_issues_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/states/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/labels/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/issue-labels/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/bulk-create-labels/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/project-members/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/views/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/project-views/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/project-estimates/") == [
            proj_meta_key(pid),
        ]
        assert keys_for_mutation_path(f"/api/workspaces/team-a/projects/{pid}/issue-dates/") == [
            proj_issues_key(pid),
        ]

    def test_workspace_and_unrelated_paths(self):
        assert keys_for_mutation_path("/api/workspaces/team-a/projects/") == [ws_meta_key("team-a")]
        assert keys_for_mutation_path("/api/workspaces/team-a/invitations/") == [ws_meta_key("team-a")]
        assert keys_for_mutation_path("/api/workspaces/team-a/members/") == [ws_meta_key("team-a")]
        assert keys_for_mutation_path("/api/workspaces/team-a/sync-state/") == []
        assert keys_for_mutation_path("/api/users/me/") == []


@pytest.mark.unit
class TestSyncStateMiddleware:
    def test_bumps_only_on_2xx_mutation(self):
        pid = str(uuid.uuid4())
        iid = str(uuid.uuid4())
        rf = RequestFactory()

        with patch("plane.middleware.sync_state.bump_sync_keys") as mock_bump:
            mw_ok = SyncStateMiddleware(lambda _req: HttpResponse(status=200))
            mw_ok(rf.patch(f"/api/workspaces/team-a/projects/{pid}/issues/{iid}/"))
            mock_bump.assert_called_once_with([proj_issues_key(pid), issue_key(iid)])

            mock_bump.reset_mock()
            mw_ok(rf.get(f"/api/workspaces/team-a/projects/{pid}/issues/{iid}/"))
            mock_bump.assert_not_called()

            mw_err = SyncStateMiddleware(lambda _req: HttpResponse(status=400))
            mw_err(rf.post(f"/api/workspaces/team-a/projects/{pid}/issues/"))
            mock_bump.assert_not_called()

    def test_bumps_user_notif_for_self_notification_and_invite_mutations(self):
        rf = RequestFactory()
        uid = uuid.uuid4()
        req = rf.post("/api/workspaces/team-a/users/notifications/mark-all-read/")
        req.user = User(id=uid, email="notif@plane.so")

        with patch("plane.middleware.sync_state.bump_sync_keys") as mock_bump:
            mw = SyncStateMiddleware(lambda _req: HttpResponse(status=204))
            mw(req)
            mock_bump.assert_called_once_with([user_notif_key(str(uid))])

    def test_bump_sync_keys_fail_open_when_redis_errors(self):
        with patch("plane.utils.sync_state._get_redis", side_effect=RuntimeError("redis down")):
            bump_sync_keys(["sync:ws:team-a:meta"])


@pytest.mark.unit
@pytest.mark.django_db
class TestWorkspaceSyncStateEndpoint:
    def _clear_keys(self, *keys):
        get_redis_connection("default").delete(*keys)

    def test_permissions_and_invalid_uuids(self, workspace, create_user):
        url = reverse("workspace-sync-state", kwargs={"slug": workspace.slug})

        anon_client = APIClient()
        assert anon_client.get(url).status_code in {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}

        outsider = UserFactory(email=f"outsider-{uuid.uuid4()}@plane.so")
        outsider_client = APIClient()
        outsider_client.force_authenticate(user=outsider)
        assert outsider_client.get(url).status_code == status.HTTP_403_FORBIDDEN

        member_client = APIClient()
        member_client.force_authenticate(user=create_user)
        resp = member_client.get(url, {"project_id": "not-a-uuid", "issue_id": "bad"})
        assert resp.status_code == status.HTTP_200_OK
        assert resp["Cache-Control"] == "no-store"
        assert "ws_meta" in resp.data
        assert "user_notif" in resp.data
        assert "proj_issues" not in resp.data
        assert "issue" not in resp.data

    def test_mutation_and_invite_bump_reflect_in_sync_state(self, workspace, create_user):
        project = Project.objects.create(name="Sync Proj", identifier="SYNC", workspace=workspace)
        issue_id = str(uuid.uuid4())
        pid = str(project.id)
        keys = [
            ws_meta_key(workspace.slug),
            proj_issues_key(pid),
            proj_meta_key(pid),
            issue_key(issue_id),
            user_notif_key(str(create_user.id)),
        ]
        self._clear_keys(*keys)

        try:
            client = APIClient()
            client.force_authenticate(user=create_user)
            url = reverse("workspace-sync-state", kwargs={"slug": workspace.slug})

            baseline = client.get(url, {"project_id": pid, "issue_id": issue_id})
            assert baseline.status_code == status.HTTP_200_OK
            assert baseline.data == {
                "ws_meta": 0,
                "user_notif": 0,
                "proj_issues": 0,
                "proj_meta": 0,
                "issue": 0,
            }

            # Middleware bumps on successful mutation
            bump_sync_keys(keys_for_mutation_path(f"/api/workspaces/{workspace.slug}/projects/{pid}/issues/{issue_id}/"))
            bump_user_notif_by_emails([create_user.email.upper()])

            updated = get_sync_state(workspace.slug, str(create_user.id), project_id=pid, issue_id=issue_id)
            assert updated["proj_issues"] == 1
            assert updated["issue"] == 1
            assert updated["user_notif"] == 1
            assert updated["proj_meta"] == 0
            assert updated["ws_meta"] == 0
        finally:
            self._clear_keys(*keys)
