# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework import status
from rest_framework.response import Response

from plane.app.permissions import WorkspaceViewerPermission
from plane.app.views.base import BaseAPIView
from plane.utils.sync_state import get_sync_state


class WorkspaceSyncStateEndpoint(BaseAPIView):
    """Return lightweight Redis revision counters for a workspace/project/issue scope."""

    permission_classes = [WorkspaceViewerPermission]

    def get(self, request, slug):
        project_id = request.GET.get("project_id") or None
        issue_id = request.GET.get("issue_id") or None
        data = get_sync_state(
            workspace_slug=slug,
            user_id=str(request.user.id),
            project_id=project_id,
            issue_id=issue_id,
        )
        return Response(data, status=status.HTTP_200_OK, headers={"Cache-Control": "no-store"})
