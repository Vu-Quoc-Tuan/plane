# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Regression tests for BaseModel.save() preserving created_by outside HTTP requests."""

import pytest

from plane.db.models import Project

pytestmark = pytest.mark.unit


def test_background_update_preserves_created_by(db, workspace, create_user):
    project = Project.objects.create(
        name="Audit Project",
        identifier="AUD",
        workspace=workspace,
        created_by=create_user,
    )
    assert project.created_by_id == create_user.id

    project.name = "Audit Project Updated"
    project.save()
    project.refresh_from_db()

    assert project.created_by_id == create_user.id
    assert project.updated_by_id is None


def test_background_create_sets_created_by_none(db, workspace):
    project = Project.objects.create(
        name="Background Created",
        identifier="BGC",
        workspace=workspace,
    )
    assert project.created_by_id is None
    assert project.updated_by_id is None
