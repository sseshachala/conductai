"""Hosted environments hide /docs, /redoc and /openapi.json (2026-12-20 scan started from the API map)."""
from __future__ import annotations

import pytest

from app.core.config import Settings


@pytest.mark.parametrize("environment", ["production", "staging", "prod", ""])
def test_docs_hidden_outside_local_by_default(environment):
    assert Settings(environment=environment).api_docs_public is False


@pytest.mark.parametrize("environment", ["local", "development"])
def test_docs_served_in_local_environment(environment):
    assert Settings(environment=environment).api_docs_public is True


def test_operator_can_enable_docs_on_a_hosted_instance():
    assert Settings(environment="production", api_docs_enabled=True).api_docs_public is True


def test_operator_can_disable_docs_locally():
    assert Settings(environment="development", api_docs_enabled=False).api_docs_public is False


def test_app_wiring_follows_the_setting():
    from app.core.config import settings
    from app.main import app
    expected = "/openapi.json" if settings.api_docs_public else None
    assert app.openapi_url == expected
    assert (app.docs_url is None) is (not settings.api_docs_public)
    assert (app.redoc_url is None) is (not settings.api_docs_public)
