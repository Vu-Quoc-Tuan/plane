# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from plane.utils.sync_state import bump_sync_keys, keys_for_mutation_path, user_notif_key

_MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class SyncStateMiddleware:
    """Bump lightweight Redis sync counters after successful mutation requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if request.method in _MUTATION_METHODS and 200 <= response.status_code < 300:
            keys = keys_for_mutation_path(request.path)
            user = getattr(request, "user", None)
            if user and user.is_authenticated:
                if "/users/notifications/" in request.path or "/users/me/workspaces/invitations/" in request.path:
                    keys.append(user_notif_key(str(user.id)))
            if keys:
                bump_sync_keys(keys)

        return response
