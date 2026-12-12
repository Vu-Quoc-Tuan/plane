# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import date
from typing import Any, Dict, List, Optional
import uuid

from django.db import models
from django.db.models import Case, Count, Exists, F, IntegerField, Min, OuterRef, Prefetch, Q, QuerySet, Value, When
from django.db.models.functions import Cast, Concat
from django.http import HttpRequest
from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import ROLE, allow_permission
from plane.app.views.base import BaseAPIView
from plane.db.models import CycleIssue, Issue, IssueAssignee, ModuleIssue, ProjectMember, State
from plane.utils.issue_filters import get_local_today

OPEN_STATE_GROUPS = ("backlog", "unstarted", "started")


def _build_avatar_url(avatar: Optional[str], avatar_asset: Any) -> Optional[str]:
    if avatar_asset:
        return f"/api/assets/v2/static/{avatar_asset}/"
    return avatar


def _parse_uuid(raw: str, param_name: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid UUID for {param_name}") from exc


class PMHealthAnalyticsBaseView(BaseAPIView):
    """Shared PM Health aggregation helpers for workspace and project endpoints."""

    def get_base_queryset(
        self,
        request: HttpRequest,
        slug: str,
        project_id: Optional[str] = None,
    ) -> tuple[QuerySet, Optional[str], QuerySet]:
        project_ids_param = str(project_id) if project_id else request.GET.get("project_ids", None)
        project_ids: Optional[List[str]] = None
        if project_ids_param:
            parsed_ids = [
                _parse_uuid(pid.strip(), "project_ids")
                for pid in project_ids_param.split(",")
                if pid.strip()
            ]
            project_ids = parsed_ids or None

        # ProjectMember uses SoftDeletionManager so deleted_at__isnull=True is enforced automatically.
        membership_filters: Dict[str, Any] = {
            "workspace__slug": slug,
            "member": request.user,
            "is_active": True,
            "project__deleted_at__isnull": True,
            "project__archived_at__isnull": True,
        }
        if project_ids is not None:
            membership_filters["project_id__in"] = project_ids

        membership_qs = ProjectMember.objects.filter(**membership_filters)
        authorized_project_ids = membership_qs.values("project_id")
        full_access_project_ids = membership_qs.filter(
            Q(role__gt=ROLE.GUEST.value) | Q(project__guest_view_all_features=True)
        ).values("project_id")
        visibility_filter = Q(project_id__in=full_access_project_ids) | Q(
            project_id__in=authorized_project_ids,
            created_by=request.user,
        )
        scope_filters: Dict[str, Any] = {
            "workspace__slug": slug,
            "project_id__in": authorized_project_ids,
        }

        raw_cycle_id = request.GET.get("cycle_id", None)
        raw_module_id = request.GET.get("module_id", None)
        cycle_id = _parse_uuid(raw_cycle_id.strip(), "cycle_id") if raw_cycle_id and raw_cycle_id.strip() else None
        module_id = (
            _parse_uuid(raw_module_id.strip(), "module_id") if raw_module_id and raw_module_id.strip() else None
        )

        if cycle_id:
            cycle_issue_ids = CycleIssue.objects.filter(
                **scope_filters,
                cycle_id=cycle_id,
            ).values("issue_id")
            queryset = Issue.issue_objects.filter(id__in=cycle_issue_ids).filter(visibility_filter)
        elif module_id:
            module_issue_ids = ModuleIssue.objects.filter(
                **scope_filters,
                module_id=module_id,
            ).values("issue_id")
            queryset = Issue.issue_objects.filter(id__in=module_issue_ids).filter(visibility_filter)
        else:
            queryset = Issue.issue_objects.filter(workspace__slug=slug).filter(visibility_filter)

        single_project_id: Optional[str] = None
        if project_id:
            single_project_id = str(project_id)
        elif project_ids and len(project_ids) == 1:
            single_project_id = project_ids[0]

        return queryset, single_project_id, authorized_project_ids

    def build_summary(self, queryset: QuerySet, today: date) -> Dict[str, Any]:
        stats = queryset.annotate(
            has_assignee=Exists(IssueAssignee.objects.filter(issue_id=OuterRef("pk"))),
        ).aggregate(
            total=Count("id"),
            open_count=Count("id", filter=Q(state__group__in=OPEN_STATE_GROUPS)),
            in_progress=Count("id", filter=Q(state__group="started")),
            not_started=Count("id", filter=Q(state__group__in=("backlog", "unstarted"))),
            completed=Count("id", filter=Q(state__group="completed")),
            cancelled=Count("id", filter=Q(state__group="cancelled")),
            overdue=Count("id", filter=Q(state__group__in=OPEN_STATE_GROUPS, target_date__lt=today)),
            due_today=Count("id", filter=Q(state__group__in=OPEN_STATE_GROUPS, target_date=today)),
            unassigned=Count("id", filter=Q(state__group__in=OPEN_STATE_GROUPS, has_assignee=False)),
            urgent_open=Count(
                "id",
                filter=Q(state__group__in=OPEN_STATE_GROUPS, priority="urgent"),
            ),
        )

        total = stats["total"] or 0
        completed = stats["completed"] or 0
        cancelled = stats["cancelled"] or 0
        active_denominator = total - cancelled
        completion_rate = round((completed / active_denominator) * 100, 1) if active_denominator > 0 else 0.0

        return {
            "total": total,
            "open_count": stats["open_count"] or 0,
            "in_progress": stats["in_progress"] or 0,
            "not_started": stats["not_started"] or 0,
            "completed": completed,
            "cancelled": cancelled,
            "overdue": stats["overdue"] or 0,
            "due_today": stats["due_today"] or 0,
            "unassigned": stats["unassigned"] or 0,
            "urgent_open": stats["urgent_open"] or 0,
            "completion_rate": completion_rate,
        }

    def build_by_state(
        self,
        queryset: QuerySet,
        single_project_id: Optional[str],
        authorized_project_ids: QuerySet,
    ) -> List[Dict[str, Any]]:
        if single_project_id:
            counts_by_state = {
                row["state_id"]: row["count"]
                for row in queryset.values("state_id").annotate(count=Count("id"))
            }
            states = State.objects.filter(
                project_id=single_project_id,
                project_id__in=authorized_project_ids,
            ).order_by("sequence")
            return [
                {
                    "id": str(state.id),
                    "name": state.name,
                    "color": state.color,
                    "group": state.group,
                    "count": counts_by_state.get(state.id, 0),
                }
                for state in states
            ]

        rows = (
            queryset.filter(state__isnull=False)
            .values("state__name", "state__color", "state__group")
            .annotate(count=Count("id"), min_sequence=Min("state__sequence"))
            .order_by("min_sequence", "-count", "state__name")
        )
        return [
            {
                "id": row["state__name"],
                "name": row["state__name"],
                "color": row["state__color"],
                "group": row["state__group"],
                "count": row["count"],
            }
            for row in rows
        ]

    def build_workload(self, queryset: QuerySet, today: date) -> List[Dict[str, Any]]:
        rows = (
            IssueAssignee.objects.filter(issue__in=queryset)
            .annotate(
                avatar_url=Case(
                    When(
                        assignee__avatar_asset__isnull=False,
                        then=Concat(
                            Value("/api/assets/v2/static/"),
                            Cast("assignee__avatar_asset", models.CharField()),
                            Value("/"),
                        ),
                    ),
                    When(assignee__avatar_asset__isnull=True, then="assignee__avatar"),
                    default=Value(None),
                    output_field=models.CharField(),
                )
            )
            .values("assignee_id", "assignee__display_name", "avatar_url")
            .annotate(
                todo_count=Count("issue_id", filter=Q(issue__state__group__in=("backlog", "unstarted")), distinct=True),
                in_progress_count=Count("issue_id", filter=Q(issue__state__group="started"), distinct=True),
                overdue_count=Count(
                    "issue_id",
                    filter=Q(issue__state__group__in=OPEN_STATE_GROUPS, issue__target_date__lt=today),
                    distinct=True,
                ),
                completed_count=Count("issue_id", filter=Q(issue__state__group="completed"), distinct=True),
            )
            .order_by("-overdue_count", "-in_progress_count", "-todo_count", "assignee__display_name")
        )

        return [
            {
                "assignee_id": str(row["assignee_id"]),
                "display_name": row["assignee__display_name"],
                "avatar_url": row["avatar_url"],
                "todo_count": row["todo_count"] or 0,
                "in_progress_count": row["in_progress_count"] or 0,
                "overdue_count": row["overdue_count"] or 0,
                "completed_count": row["completed_count"] or 0,
            }
            for row in rows
        ]

    def build_attention_items(self, queryset: QuerySet, today: date) -> List[Dict[str, Any]]:
        attention_qs = (
            queryset.filter(state__group__in=OPEN_STATE_GROUPS)
            .annotate(has_assignee=Exists(IssueAssignee.objects.filter(issue_id=OuterRef("pk"))))
            .filter(Q(target_date__lte=today) | Q(has_assignee=False) | Q(priority="urgent"))
            .annotate(
                attention_rank=Case(
                    When(target_date__lt=today, then=Value(0)),
                    When(target_date=today, then=Value(1)),
                    When(has_assignee=False, then=Value(2)),
                    default=Value(3),
                    output_field=IntegerField(),
                ),
                priority_rank=Case(
                    When(priority="urgent", then=Value(0)),
                    When(priority="high", then=Value(1)),
                    When(priority="medium", then=Value(2)),
                    When(priority="low", then=Value(3)),
                    default=Value(4),
                    output_field=IntegerField(),
                ),
            )
            .select_related("state", "project")
            .prefetch_related(
                Prefetch(
                    "issue_assignee",
                    queryset=IssueAssignee.objects.select_related("assignee").order_by("created_at"),
                )
            )
            .order_by("attention_rank", F("target_date").asc(nulls_last=True), "priority_rank", "-created_at")[:10]
        )

        items: List[Dict[str, Any]] = []
        for issue in attention_qs:
            assignees = [
                {
                    "id": str(link.assignee_id),
                    "display_name": link.assignee.display_name,
                    "avatar_url": _build_avatar_url(link.assignee.avatar, link.assignee.avatar_asset_id),
                }
                for link in issue.issue_assignee.all()
            ]
            if issue.target_date and issue.target_date < today:
                reason = "overdue"
                days_overdue = (today - issue.target_date).days
            elif issue.target_date and issue.target_date == today:
                reason = "due_today"
                days_overdue = 0
            elif not assignees:
                reason = "unassigned"
                days_overdue = 0
            else:
                reason = "urgent"
                days_overdue = 0

            items.append(
                {
                    "id": str(issue.id),
                    "sequence_id": issue.sequence_id,
                    "project_id": str(issue.project_id),
                    "project_identifier": issue.project.identifier,
                    "name": issue.name,
                    "priority": issue.priority,
                    "target_date": issue.target_date.isoformat() if issue.target_date else None,
                    "reason": reason,
                    "days_overdue": days_overdue,
                    "state": (
                        {
                            "id": str(issue.state.id),
                            "name": issue.state.name,
                            "color": issue.state.color,
                            "group": issue.state.group,
                        }
                        if issue.state
                        else None
                    ),
                    "assignees": assignees,
                }
            )
        return items

    def build_pm_health_response(
        self,
        request: HttpRequest,
        slug: str,
        project_id: Optional[str] = None,
    ) -> Response:
        today = get_local_today()
        try:
            queryset, single_project_id, authorized_project_ids = self.get_base_queryset(
                request=request,
                slug=slug,
                project_id=project_id,
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "as_of": today.isoformat(),
                "summary": self.build_summary(queryset=queryset, today=today),
                "by_state": self.build_by_state(
                    queryset=queryset,
                    single_project_id=single_project_id,
                    authorized_project_ids=authorized_project_ids,
                ),
                "workload": self.build_workload(queryset=queryset, today=today),
                "attention_items": self.build_attention_items(queryset=queryset, today=today),
            },
            status=status.HTTP_200_OK,
        )


class WorkspacePMHealthAnalyticsEndpoint(PMHealthAnalyticsBaseView):
    """Return PM Health KPIs, state breakdown, team workload, and urgent items for workspace scope."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def get(self, request: HttpRequest, slug: str) -> Response:
        return self.build_pm_health_response(request=request, slug=slug)


class ProjectPMHealthAnalyticsEndpoint(PMHealthAnalyticsBaseView):
    """Return PM Health KPIs, state breakdown, team workload, and urgent items for project/cycle/module scope."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def get(self, request: HttpRequest, slug: str, project_id: str) -> Response:
        return self.build_pm_health_response(request=request, slug=slug, project_id=project_id)
