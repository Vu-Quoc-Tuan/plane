# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone as dt_timezone
import uuid
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient, APIRequestFactory

from plane.app.permissions import ROLE
from plane.db.models import Cycle, CycleIssue, Issue, IssueAssignee, Project, ProjectMember, State, WorkspaceMember
from plane.tests.factories import UserFactory
from plane.utils.filters.filter_backend import ComplexFilterBackend
from plane.utils.filters.filterset import IssueFilterSet
from plane.utils.issue_filters import date_filter, get_local_today


@pytest.mark.unit
class TestTodayDateFilter:
    def test_get_local_today_respects_app_timezone(self):
        # 2026-12-10 20:00:00 UTC == 2026-12-11 03:00:00 Asia/Ho_Chi_Minh (+07:00)
        fixed_utc = datetime(2026, 12, 10, 20, 0, 0, tzinfo=dt_timezone.utc)
        with patch("plane.utils.issue_filters.timezone.now", return_value=fixed_utc):
            with override_settings(APP_TIME_ZONE="Asia/Ho_Chi_Minh"):
                assert get_local_today() == date(2026, 12, 11)
            with override_settings(APP_TIME_ZONE="UTC"):
                assert get_local_today() == date(2026, 12, 10)

    def test_date_filter_today_modes(self):
        fixed_today = date(2026, 12, 10)
        with patch("plane.utils.issue_filters.get_local_today", return_value=fixed_today):
            f_exact = {}
            date_filter(f_exact, "target_date", ["today;exact"])
            assert f_exact == {"target_date": fixed_today}

            f_before = {}
            date_filter(f_before, "start_date", ["today;before"])
            assert f_before == {"start_date__lte": fixed_today}

            f_after = {}
            date_filter(f_after, "target_date", ["today;after"])
            assert f_after == {"target_date__gte": fixed_today}


@pytest.mark.unit
@pytest.mark.django_db
class TestPMHealthAnalyticsEndpoints:
    def test_permissions_and_pm_health_metrics(self, workspace, create_user):
        WorkspaceMember.objects.get_or_create(
            workspace=workspace,
            member=create_user,
            defaults={"role": ROLE.ADMIN.value, "is_active": True},
        )
        member_two = UserFactory(email=f"dev-{uuid.uuid4()}@plane.so", display_name="Dev Two")
        WorkspaceMember.objects.get_or_create(
            workspace=workspace,
            member=member_two,
            defaults={"role": ROLE.MEMBER.value, "is_active": True},
        )
        outsider = UserFactory(email=f"outsider-{uuid.uuid4()}@plane.so")

        project = Project.objects.create(name="Health Proj", identifier="HLTH", workspace=workspace)
        ProjectMember.objects.get_or_create(
            workspace=workspace,
            project=project,
            member=create_user,
            defaults={"role": ROLE.ADMIN.value, "is_active": True},
        )
        ProjectMember.objects.get_or_create(
            workspace=workspace,
            project=project,
            member=member_two,
            defaults={"role": ROLE.MEMBER.value, "is_active": True},
        )

        st_backlog = State.objects.create(
            name="Backlog", color="#60646C", group="backlog", project=project, workspace=workspace, sequence=10000
        )
        st_started = State.objects.create(
            name="In Progress", color="#F59E0B", group="started", project=project, workspace=workspace, sequence=20000
        )
        State.objects.create(
            name="Review", color="#06B6D4", group="started", project=project, workspace=workspace, sequence=30000
        )
        st_done = State.objects.create(
            name="Done", color="#46A758", group="completed", project=project, workspace=workspace, sequence=40000
        )
        st_cancelled = State.objects.create(
            name="Cancelled", color="#9AA4BC", group="cancelled", project=project, workspace=workspace, sequence=50000
        )

        today = date(2026, 12, 10)
        # 1. Overdue, urgent, assigned to create_user
        iss_overdue = Issue.objects.create(
            name="Overdue urgent",
            project=project,
            workspace=workspace,
            state=st_started,
            priority="urgent",
            start_date=today - timedelta(days=5),
            target_date=today - timedelta(days=2),
        )
        IssueAssignee.objects.create(issue=iss_overdue, assignee=create_user, project=project, workspace=workspace)

        # 2. Active today & due today, unassigned, high priority
        Issue.objects.create(
            name="Due today unassigned",
            project=project,
            workspace=workspace,
            state=st_backlog,
            priority="high",
            start_date=today - timedelta(days=1),
            target_date=today,
        )

        # 3. Completed issue (should NOT be in open / overdue even with past target_date)
        iss_done = Issue.objects.create(
            name="Already done",
            project=project,
            workspace=workspace,
            state=st_done,
            priority="medium",
            target_date=today - timedelta(days=1),
        )
        IssueAssignee.objects.create(issue=iss_done, assignee=create_user, project=project, workspace=workspace)

        # 4. Cancelled issue (excluded from completion_rate denominator)
        Issue.objects.create(
            name="Dropped item",
            project=project,
            workspace=workspace,
            state=st_cancelled,
            priority="low",
        )

        # 5. Open item shared between both users (active today, assigned, high -> excluded from attention)
        iss_shared = Issue.objects.create(
            name="Shared today task",
            project=project,
            workspace=workspace,
            state=st_started,
            priority="high",
            start_date=today,
            target_date=today + timedelta(days=2),
        )
        IssueAssignee.objects.create(issue=iss_shared, assignee=create_user, project=project, workspace=workspace)
        IssueAssignee.objects.create(issue=iss_shared, assignee=member_two, project=project, workspace=workspace)

        # 6. Assigned urgent task with no due date (included in attention_items with reason="urgent")
        iss_urgent = Issue.objects.create(
            name="Urgent open task",
            project=project,
            workspace=workspace,
            state=st_backlog,
            priority="urgent",
        )
        IssueAssignee.objects.create(issue=iss_urgent, assignee=member_two, project=project, workspace=workspace)

        project_url = reverse(
            "project-pm-health-analytics",
            kwargs={"slug": workspace.slug, "project_id": project.id},
        )
        workspace_url = reverse("workspace-pm-health-analytics", kwargs={"slug": workspace.slug})

        # Unauthenticated & outsider blocked
        anon_client = APIClient()
        assert anon_client.get(project_url).status_code in {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}

        outsider_client = APIClient()
        outsider_client.force_authenticate(user=outsider)
        assert outsider_client.get(project_url).status_code == status.HTTP_403_FORBIDDEN
        assert outsider_client.get(workspace_url).status_code == status.HTTP_403_FORBIDDEN

        client = APIClient()
        client.force_authenticate(user=create_user)

        with patch("plane.app.views.analytic.pm_health.get_local_today", return_value=today):
            resp = client.get(project_url)
            assert resp.status_code == status.HTTP_200_OK
            data = resp.data

            assert data["as_of"] == "2026-12-10"
            assert data["summary"] == {
                "total": 6,
                "open_count": 4,
                "in_progress": 2,
                "not_started": 2,
                "completed": 1,
                "cancelled": 1,
                "overdue": 1,
                "due_today": 1,
                "unassigned": 1,
                "urgent_open": 2,
                "completion_rate": 20.0,  # 1 completed / (6 total - 1 cancelled)
            }

            # All states in project are included (including Review with 0 issues)
            state_counts = {item["name"]: item["count"] for item in data["by_state"]}
            assert state_counts == {
                "Backlog": 2,
                "In Progress": 2,
                "Review": 0,
                "Done": 1,
                "Cancelled": 1,
            }

            # Team workload sorted by overdue desc, in_progress desc, todo desc
            workload_by_id = {row["assignee_id"]: row for row in data["workload"]}
            assert workload_by_id[str(create_user.id)]["todo_count"] == 0
            assert workload_by_id[str(create_user.id)]["in_progress_count"] == 2
            assert workload_by_id[str(create_user.id)]["overdue_count"] == 1
            assert workload_by_id[str(create_user.id)]["completed_count"] == 1
            assert workload_by_id[str(member_two.id)]["todo_count"] == 1
            assert workload_by_id[str(member_two.id)]["in_progress_count"] == 1
            assert workload_by_id[str(member_two.id)]["overdue_count"] == 0

            # Attention items: overdue comes before due_today, urgent included, assigned high-priority excluded
            assert [item["name"] for item in data["attention_items"]] == [
                "Overdue urgent",
                "Due today unassigned",
                "Urgent open task",
            ]
            assert data["attention_items"][0]["reason"] == "overdue"
            assert data["attention_items"][0]["days_overdue"] == 2
            assert data["attention_items"][1]["reason"] == "due_today"
            assert data["attention_items"][2]["reason"] == "urgent"

            # Cycle scoping narrows counts
            cycle = Cycle.objects.create(name="Sprint 1", project=project, workspace=workspace, owned_by=create_user)
            CycleIssue.objects.create(cycle=cycle, issue=iss_overdue, project=project, workspace=workspace)
            cycle_resp = client.get(project_url, {"cycle_id": str(cycle.id)})
            assert cycle_resp.status_code == status.HTTP_200_OK
            assert cycle_resp.data["summary"]["total"] == 1
            assert cycle_resp.data["summary"]["overdue"] == 1

            # Workspace endpoint respects project_ids
            ws_resp = client.get(workspace_url, {"project_ids": str(project.id)})
            assert ws_resp.status_code == status.HTTP_200_OK
            assert ws_resp.data["summary"]["total"] == 6

            # Workspace member who is NOT a member of the private project sees empty state/metrics
            non_project_ws_member = UserFactory(email=f"wsonly-{uuid.uuid4()}@plane.so")
            WorkspaceMember.objects.get_or_create(
                workspace=workspace,
                member=non_project_ws_member,
                defaults={"role": ROLE.MEMBER.value, "is_active": True},
            )
            ws_only_client = APIClient()
            ws_only_client.force_authenticate(user=non_project_ws_member)
            priv_resp = ws_only_client.get(workspace_url, {"project_ids": str(project.id)})
            assert priv_resp.status_code == status.HTTP_200_OK
            assert priv_resp.data["summary"]["total"] == 0
            assert priv_resp.data["by_state"] == []

            # Soft-deleted ProjectMember (even with is_active=True) must no longer count project items
            revoked_user = UserFactory(email=f"revoked-{uuid.uuid4()}@plane.so")
            WorkspaceMember.objects.get_or_create(
                workspace=workspace,
                member=revoked_user,
                defaults={"role": ROLE.MEMBER.value, "is_active": True},
            )
            revoked_pm = ProjectMember.objects.create(
                workspace=workspace,
                project=project,
                member=revoked_user,
                role=ROLE.MEMBER.value,
                is_active=True,
            )
            revoked_client = APIClient()
            revoked_client.force_authenticate(user=revoked_user)
            before_revoke = revoked_client.get(workspace_url)
            assert before_revoke.status_code == status.HTTP_200_OK
            assert before_revoke.data["summary"]["total"] == 6

            with patch("plane.db.mixins.soft_delete_related_objects.delay"):
                revoked_pm.delete()
            after_revoke_ws = revoked_client.get(workspace_url)
            assert after_revoke_ws.status_code == status.HTTP_200_OK
            assert after_revoke_ws.data["summary"]["total"] == 0
            assert after_revoke_ws.data["by_state"] == []
            assert after_revoke_ws.data["workload"] == []
            assert after_revoke_ws.data["attention_items"] == []
            assert revoked_client.get(project_url).status_code == status.HTTP_403_FORBIDDEN

            # Workspace member who is a Project Guest (guest_view_all_features=False)
            # must only see work items they created in workspace PM Health.
            guest_user = UserFactory(email=f"guest-{uuid.uuid4()}@plane.so")
            WorkspaceMember.objects.get_or_create(
                workspace=workspace,
                member=guest_user,
                defaults={"role": ROLE.MEMBER.value, "is_active": True},
            )
            ProjectMember.objects.create(
                workspace=workspace,
                project=project,
                member=guest_user,
                role=ROLE.GUEST.value,
                is_active=True,
            )
            guest_client = APIClient()
            guest_client.force_authenticate(user=guest_user)

            guest_ws_resp = guest_client.get(workspace_url)
            assert guest_ws_resp.status_code == status.HTTP_200_OK
            assert guest_ws_resp.data["summary"]["total"] == 0
            assert guest_ws_resp.data["by_state"] == []
            assert guest_ws_resp.data["workload"] == []
            assert guest_ws_resp.data["attention_items"] == []

            guest_proj_filter_resp = guest_client.get(workspace_url, {"project_ids": str(project.id)})
            assert guest_proj_filter_resp.status_code == status.HTTP_200_OK
            assert guest_proj_filter_resp.data["summary"]["total"] == 0
            assert guest_proj_filter_resp.data["workload"] == []
            assert guest_proj_filter_resp.data["attention_items"] == []
            assert guest_client.get(project_url).status_code == status.HTTP_403_FORBIDDEN

            ws_chart_url = f"/api/workspaces/{workspace.slug}/advance-analytics-charts/"
            ws_adv_url = f"/api/workspaces/{workspace.slug}/advance-analytics/"
            proj_chart_url = f"/api/workspaces/{workspace.slug}/projects/{project.id}/advance-analytics-charts/"

            chart_before = guest_client.get(ws_chart_url, {"type": "work-items"})
            assert chart_before.status_code == status.HTTP_200_OK
            assert sum(pt["created_issues"] for pt in chart_before.data["data"]) == 0
            ov_before = guest_client.get(ws_adv_url, {"tab": "overview"})
            assert ov_before.status_code == status.HTTP_200_OK
            assert ov_before.data["total_work_items"]["count"] == 0
            proj_chart_before = guest_client.get(proj_chart_url, {"type": "work-items"})
            assert proj_chart_before.status_code == status.HTTP_200_OK
            assert sum(pt["created_issues"] for pt in proj_chart_before.data["data"]) == 0

            Issue.objects.create(
                name="Guest own urgent task",
                project=project,
                workspace=workspace,
                state=st_started,
                priority="urgent",
                created_by=guest_user,
            )
            guest_own_resp = guest_client.get(workspace_url)
            assert guest_own_resp.status_code == status.HTTP_200_OK
            assert guest_own_resp.data["summary"]["total"] == 1
            assert [item["name"] for item in guest_own_resp.data["attention_items"]] == ["Guest own urgent task"]

            chart_own = guest_client.get(ws_chart_url, {"type": "work-items"})
            assert chart_own.status_code == status.HTTP_200_OK
            assert sum(pt["created_issues"] for pt in chart_own.data["data"]) == 1
            ov_own = guest_client.get(ws_adv_url, {"tab": "overview"})
            assert ov_own.status_code == status.HTTP_200_OK
            assert ov_own.data["total_work_items"]["count"] == 1
            proj_chart_own = guest_client.get(proj_chart_url, {"type": "work-items"})
            assert proj_chart_own.status_code == status.HTTP_200_OK
            assert sum(pt["created_issues"] for pt in proj_chart_own.data["data"]) == 1

            project.guest_view_all_features = True
            project.save(update_fields=["guest_view_all_features"])
            guest_all_resp = guest_client.get(workspace_url)
            assert guest_all_resp.status_code == status.HTTP_200_OK
            assert guest_all_resp.data["summary"]["total"] == 7

            chart_all = guest_client.get(ws_chart_url, {"type": "work-items"})
            assert chart_all.status_code == status.HTTP_200_OK
            assert sum(pt["created_issues"] for pt in chart_all.data["data"]) == 7
            ov_all = guest_client.get(ws_adv_url, {"tab": "overview"})
            assert ov_all.status_code == status.HTTP_200_OK
            assert ov_all.data["total_work_items"]["count"] == 7

            # Invalid UUID query params return 400 rather than ORM ValidationError (500)
            assert client.get(workspace_url, {"project_ids": "not-a-uuid"}).status_code == status.HTTP_400_BAD_REQUEST
            assert client.get(workspace_url, {"cycle_id": "not-a-uuid"}).status_code == status.HTTP_400_BAD_REQUEST
            assert client.get(workspace_url, {"module_id": "not-a-uuid"}).status_code == status.HTTP_400_BAD_REQUEST
            assert client.get(project_url, {"cycle_id": "bad"}).status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.unit
@pytest.mark.django_db
class TestScheduleRichFilter:
    def test_complex_filter_backend_schedule_presets(self, workspace, create_user):
        project = Project.objects.create(name="Schedule Proj", identifier="SCHD", workspace=workspace)
        st_started = State.objects.create(
            name="In Progress", color="#F59E0B", group="started", project=project, workspace=workspace, sequence=10000
        )
        st_done = State.objects.create(
            name="Done", color="#46A758", group="completed", project=project, workspace=workspace, sequence=20000
        )
        st_cancelled = State.objects.create(
            name="Cancelled", color="#9AA4BC", group="cancelled", project=project, workspace=workspace, sequence=30000
        )

        today = date(2026, 12, 10)
        iss_span = Issue.objects.create(
            name="Span today",
            project=project,
            workspace=workspace,
            state=st_started,
            start_date=today - timedelta(days=2),
            target_date=today + timedelta(days=2),
        )
        iss_start_only = Issue.objects.create(
            name="Start today no target",
            project=project,
            workspace=workspace,
            state=st_started,
            start_date=today,
        )
        iss_due_today = Issue.objects.create(
            name="Due today",
            project=project,
            workspace=workspace,
            state=st_started,
            target_date=today,
        )
        iss_overdue = Issue.objects.create(
            name="Overdue open",
            project=project,
            workspace=workspace,
            state=st_started,
            target_date=today - timedelta(days=1),
        )
        Issue.objects.create(
            name="Past done",
            project=project,
            workspace=workspace,
            state=st_done,
            target_date=today - timedelta(days=1),
        )
        Issue.objects.create(
            name="Past cancelled",
            project=project,
            workspace=workspace,
            state=st_cancelled,
            target_date=today - timedelta(days=1),
        )
        Issue.objects.create(
            name="Future item",
            project=project,
            workspace=workspace,
            state=st_started,
            start_date=today + timedelta(days=3),
            target_date=today + timedelta(days=5),
        )

        class DummyView:
            filterset_class = IssueFilterSet

        backend = ComplexFilterBackend()
        req = APIRequestFactory().get("/")
        base_qs = Issue.issue_objects.filter(project=project)

        with patch("plane.utils.filters.filterset.get_local_today", return_value=today):
            active_names = set(
                backend.filter_queryset(
                    req, base_qs, DummyView(), filter_data={"schedule__exact": "active_today"}
                ).values_list("id", flat=True)
            )
            assert active_names == {iss_span.id, iss_start_only.id, iss_due_today.id}

            due_names = set(
                backend.filter_queryset(
                    req, base_qs, DummyView(), filter_data={"schedule__exact": "due_today"}
                ).values_list("id", flat=True)
            )
            assert due_names == {iss_due_today.id}

            overdue_names = set(
                backend.filter_queryset(
                    req, base_qs, DummyView(), filter_data={"schedule__exact": "overdue"}
                ).values_list("id", flat=True)
            )
            assert overdue_names == {iss_overdue.id}

            combo_names = set(
                backend.filter_queryset(
                    req, base_qs, DummyView(), filter_data={"schedule__in": "due_today,overdue"}
                ).values_list("id", flat=True)
            )
            assert combo_names == {iss_due_today.id, iss_overdue.id}
