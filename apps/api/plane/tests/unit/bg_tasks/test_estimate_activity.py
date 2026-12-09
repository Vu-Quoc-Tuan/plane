# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Regression tests for track_estimate_points when setting or clearing an estimate."""

import pytest

from plane.bgtasks.issue_activities_task import track_estimate_points
from plane.db.models import Estimate, EstimatePoint, Issue, Project

pytestmark = pytest.mark.unit


@pytest.fixture
def estimate_context(db, workspace, create_user):
    project = Project.objects.create(name="Est", identifier="EST", workspace=workspace, created_by=create_user)
    estimate = Estimate.objects.create(name="Points", type="points", project=project, workspace=workspace)
    point = EstimatePoint.objects.create(estimate=estimate, project=project, workspace=workspace, key=1, value="3")
    issue = Issue.objects.create(name="Estimated issue", project=project, workspace=workspace)
    return {"project": project, "workspace": workspace, "user": create_user, "point": point, "issue": issue}


def test_clearing_estimate_records_removed_activity(estimate_context):
    point = estimate_context["point"]
    activities = []

    track_estimate_points(
        requested_data={"estimate_point": None},
        current_instance={"estimate_point": str(point.id)},
        issue_id=str(estimate_context["issue"].id),
        project_id=str(estimate_context["project"].id),
        workspace_id=str(estimate_context["workspace"].id),
        actor_id=str(estimate_context["user"].id),
        issue_activities=activities,
        epoch=1,
    )

    assert len(activities) == 1
    assert activities[0].verb == "removed"
    assert activities[0].field == "estimate_points"
    assert activities[0].old_value == "3"
    assert activities[0].new_value is None


def test_setting_estimate_records_updated_activity(estimate_context):
    point = estimate_context["point"]
    activities = []

    track_estimate_points(
        requested_data={"estimate_point": str(point.id)},
        current_instance={"estimate_point": None},
        issue_id=str(estimate_context["issue"].id),
        project_id=str(estimate_context["project"].id),
        workspace_id=str(estimate_context["workspace"].id),
        actor_id=str(estimate_context["user"].id),
        issue_activities=activities,
        epoch=1,
    )

    assert len(activities) == 1
    assert activities[0].verb == "updated"
    assert activities[0].field == "estimate_points"
    assert activities[0].old_value is None
    assert activities[0].new_value == "3"


def test_clearing_missing_estimate_returns_without_error(estimate_context):
    activities = []

    track_estimate_points(
        requested_data={"estimate_point": None},
        current_instance={"estimate_point": "00000000-0000-0000-0000-000000000000"},
        issue_id=str(estimate_context["issue"].id),
        project_id=str(estimate_context["project"].id),
        workspace_id=str(estimate_context["workspace"].id),
        actor_id=str(estimate_context["user"].id),
        issue_activities=activities,
        epoch=1,
    )

    assert activities == []
