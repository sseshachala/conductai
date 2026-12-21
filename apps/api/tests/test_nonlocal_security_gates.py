"""CORS wildcard and gateway rate-limit fail mode apply to every non-local environment."""
import pytest

from app.core.config import Settings, validate_cors_origins
from app.core.config import settings
from app.modules.guard.gateway_phase_policy import rate_limit_fail_closed


@pytest.mark.parametrize("env", ["production", "prod", "staging", "preview", "Production "])
def test_cors_wildcard_refused_outside_local(env):
    with pytest.raises(RuntimeError, match="non-local"):
        validate_cors_origins(Settings(environment=env, allowed_origins="*"))


@pytest.mark.parametrize("env", ["local", "development"])
def test_cors_wildcard_allowed_locally(env):
    validate_cors_origins(Settings(environment=env, allowed_origins="*"))


def test_cors_explicit_origins_allowed_everywhere():
    validate_cors_origins(Settings(environment="staging", allowed_origins="https://conductai.ai"))


@pytest.mark.parametrize("env,canonical,expected", [
    ("production", True, True),
    ("staging", True, True),
    ("prod", True, True),
    ("staging", False, False),
    ("local", True, False),
    ("development", True, False),
])
def test_rate_limit_fail_mode(monkeypatch, env, canonical, expected):
    monkeypatch.setattr(settings, "environment", env)
    assert rate_limit_fail_closed(canonical) is expected
