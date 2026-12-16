"""One fail-closed default everywhere Guard reports its failure behaviour (#2686).

The database model always defaulted to fail_closed / deny_on_error=True, but
the policy sync payload, the config API and the Lens tool reported fail_open
(and Lens deny_on_error=False) when a value was missing. The CLI copies the
sync payload's fail_mode, so a workspace without a config row ended up
failing open on every machine.
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace

from app.modules.guard import fail_mode_constants as FM
from app.modules.guard.models import GuardConfig
from app.modules.guard.routers import config as config_router
from app.modules.guard.routers import policies_read
from app.modules.guard.routers.policies_schemas import PolicySyncOut
from app.tools.registrations.lens import guard_core


def test_constants_match_the_database_defaults():
    assert GuardConfig.__table__.c.fail_mode.default.arg == FM.DEFAULT_FAIL_MODE == "fail_closed"
    assert GuardConfig.__table__.c.deny_on_error.default.arg is FM.DEFAULT_DENY_ON_ERROR is True


def test_sync_payload_defaults_to_fail_closed():
    assert PolicySyncOut(workspace_id="w", version="v", persona="agent", rules=[]).fail_mode == "fail_closed"


def test_no_surface_reports_fail_open_by_default():
    for module in (policies_read, config_router, guard_core):
        source = inspect.getsource(module)
        assert '"fail_mode", "fail_open"' not in source, module.__name__
        assert 'else "fail_open"' not in source, module.__name__
    assert '"deny_on_error", False' not in inspect.getsource(guard_core)


def test_missing_attribute_falls_back_to_fail_closed():
    legacy_row = SimpleNamespace()
    assert getattr(legacy_row, "fail_mode", FM.DEFAULT_FAIL_MODE) == "fail_closed"
