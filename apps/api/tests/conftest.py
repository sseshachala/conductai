"""
Shared test fixtures + safety nets.

Tests should run without a real Postgres or Redis — these set env vars early
so the settings module picks up dev-safe defaults even if the developer hasn't
sourced an .env file.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Make `import app.*` resolve from the apps/api root so tests don't depend on
# the cwd they're invoked from.
HERE = Path(__file__).resolve()
APPS_API = HERE.parent.parent
if str(APPS_API) not in sys.path:
    sys.path.insert(0, str(APPS_API))

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test_marshal")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
# Every test client shares one address, so the probe-burst limiter would trip on
# the suite's own 401/403s and 429 later tests. tests/test_probe_burst.py enables it.
os.environ["PROBE_LIMITER_ENABLED"] = "false"
os.environ["ANON_LIMIT_ENABLED"] = "false"  # shared TestClient IP would trip per-IP caps
os.environ["GATEKEEPER_ENABLED"] = "false"  # no per-request Redis counters in the suite

# SQLAlchemy 2.1 maps bare postgresql:// to psycopg (v3), which we don't
# install. Many tests build engines straight from these env vars, so pin
# them all to psycopg2 once here. Inlined (not imported from app.core.config)
# so settings aren't loaded before the env defaults below are in place.
for _key, _val in list(os.environ.items()):
    if _key.endswith(("DATABASE_URL", "DB_URL")):
        if _val.startswith("postgres://"):
            _val = _val.replace("postgres://", "postgresql://", 1)
        if _val.startswith("postgresql://") and "+psycopg2" not in _val:
            os.environ[_key] = _val.replace("postgresql://", "postgresql+psycopg2://", 1)
# CI passes ANTHROPIC_API_KEY as an empty string when the GH secret isn't set,
# so setdefault() is a no-op — force a non-empty dummy so the LLM client's
# missing-key check doesn't short-circuit patched tests.
if not os.environ.get("ANTHROPIC_API_KEY"):
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-dummy-key"
os.environ.setdefault("ENCRYPTION_KEY", "test-key-32-bytes-long-xxxxxxxx!")

# ── Patch require_permission to a permissive noop BEFORE app.main is imported.
# `require_permission("perm.name")` is a FACTORY called at route-definition time;
# FastAPI stores the returned _check closure in Depends(). Overriding the factory
# via app.dependency_overrides[require_permission] doesn't work — the override
# never fires because FastAPI looks up the closure, not the factory.
# Patching the factory HERE (before routers register) makes all routes use the
# permissive check. Tests that need to exercise real permission enforcement should
# use the `real_require_permission` fixture below to restore the original.
import app.core.auth as _auth_mod  # noqa: E402

_ORIG_REQUIRE_PERMISSION = _auth_mod.require_permission


def _permissive_permission(permission: str):
    async def _check() -> str:
        return "admin"
    # Tag so test_endpoint_matrix can find each route's declared permission at
    # runtime by walking route.dependant.dependencies.
    _check.__conduct_permission__ = permission  # type: ignore[attr-defined]
    return _check


_auth_mod.require_permission = _permissive_permission


import pytest  # noqa: E402
import pytest_forked  # noqa: E402

# pytest 9.2 stores TestReport.nodeid as a NodeId object in ``_id``; pytest-forked
# marshals report dicts out of the child and cannot serialise it, so every
# forked test exited with status 3. Send the plain nodeid instead.
_serialize_forked_report = pytest_forked.serialize_report


def _serialize_report_with_plain_nodeid(rep):
    data = _serialize_forked_report(rep)
    if "_id" in data:
        del data["_id"]
        data["nodeid"] = rep.nodeid
    return data


pytest_forked.serialize_report = _serialize_report_with_plain_nodeid


@pytest.fixture
def local_development_auth(monkeypatch):
    """Explicit opt-in for endpoint tests that do not exercise authentication."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_mode", "development")
    monkeypatch.setattr(settings, "environment", "local")


@pytest.fixture
def real_require_permission():
    """Opt-in: restore the real require_permission factory. Note: routes
    already-registered still use the permissive closure — this only affects
    future require_permission() calls at test time. Tests that need to verify
    HTTP-endpoint RBAC should call check_permission() directly instead of
    hitting the route, because rebuilding the FastAPI Dependant subtree
    (user_id/workspace_id/credentials sub-deps) at fixture time is fragile."""
    _auth_mod.require_permission = _ORIG_REQUIRE_PERMISSION
    yield
    _auth_mod.require_permission = _permissive_permission



# ── PR 6a — gateway revision cache isolation (autouse) ────────────────────
# The revision cache is a process-global singleton. Without clearing between
# tests, a revision_id used by test A leaks into test B and short-circuits
# the DB-mock path. Autouse fixture below clears the cache before every
# test in the whole suite. Cheap: cache is a small dict, clear() is O(size).

@pytest.fixture(autouse=True)
def _reset_gateway_revision_cache():
    try:
        from app.modules.guard.gateway_revision_cache import clear as _clear
        _clear()
    except Exception:
        pass
    yield
