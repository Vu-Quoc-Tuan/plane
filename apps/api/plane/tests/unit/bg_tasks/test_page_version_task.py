# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Regression tests for track_page_version reading Page.description_json."""

import json

import pytest

from plane.bgtasks.page_version_task import track_page_version
from plane.db.models import Page, PageVersion

pytestmark = pytest.mark.unit


def test_track_page_version_creates_and_coalesces_versions(db, workspace, create_user):
    page = Page.objects.create(
        workspace=workspace,
        owned_by=create_user,
        name="Spec",
        description_html="<p>v1</p>",
        description_json={"type": "doc", "content": [{"type": "paragraph", "text": "v1"}]},
    )

    track_page_version(str(page.id), json.dumps({"description_html": "<p>old</p>"}), str(create_user.id))

    versions = PageVersion.objects.filter(page=page)
    assert versions.count() == 1
    version = versions.first()
    assert version.description_json == page.description_json
    assert version.description_html == "<p>v1</p>"

    page.description_html = "<p>v2</p>"
    page.description_json = {"type": "doc", "content": [{"type": "paragraph", "text": "v2"}]}
    page.save()

    track_page_version(str(page.id), json.dumps({"description_html": "<p>v1</p>"}), str(create_user.id))

    assert PageVersion.objects.filter(page=page).count() == 1
    version.refresh_from_db()
    assert version.description_json == page.description_json
    assert version.description_html == "<p>v2</p>"
