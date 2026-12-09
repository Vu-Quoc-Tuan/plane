# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unit tests for the ANON_RATE_LIMIT setting."""

import importlib

import pytest

from plane.settings import common


@pytest.fixture
def load_throttle_rates(monkeypatch):
    """Re-execute settings/common.py with ANON_RATE_LIMIT set to ``value`` (None = unset)."""

    def _load(value):
        if value is None:
            monkeypatch.delenv("ANON_RATE_LIMIT", raising=False)
        else:
            monkeypatch.setenv("ANON_RATE_LIMIT", value)
        return importlib.reload(common).REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]

    yield _load
    monkeypatch.undo()
    importlib.reload(common)


@pytest.mark.unit
class TestAnonRateLimitSetting:
    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_unset_or_blank_defaults_to_300_per_minute(self, load_throttle_rates, value):
        assert load_throttle_rates(value)["anon"] == "300/minute"

    def test_custom_rate_is_applied(self, load_throttle_rates):
        assert load_throttle_rates("1000/minute")["anon"] == "1000/minute"
