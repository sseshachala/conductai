"""Gateway-host route allowlist middleware (report / enforce / off)."""
import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware import gateway_route_constants as C
from app.middleware.gateway_routes import (
    GatewayRouteAllowlistMiddleware, is_allowed, parse_mode, path_template,
)

PATHS = [
    "/gateway/v1/anthropic/v1/messages", "/health", "/mcp", "/mcp/tools",
    "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-authorization-server",
    "/workspaces/abc/credentials", "/docs", "/redoc", "/openapi.json", "/mcp-servers",
    "/oauth/token", "/guard/events",
]


def _client(mode, extra=()):
    app = FastAPI()

    @app.api_route("/{p:path}", methods=["GET", "POST"])
    async def _any(p: str):
        return {"ok": p}

    app.add_middleware(GatewayRouteAllowlistMiddleware, mode=mode, extra_prefixes=extra)
    return TestClient(app)


@pytest.mark.parametrize("path", PATHS[:6])
def test_enforce_allows_allowlisted(path):
    assert _client("enforce").get(path).status_code == 200


def test_enforce_post_mcp_allowed():
    assert _client("enforce").post("/mcp", json={}).status_code == 200


@pytest.mark.parametrize("path", PATHS[6:])
def test_enforce_404s_everything_else(path):
    r = _client("enforce").get(path)
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_enforce_rejects_traversal_and_double_slash():
    c = _client("enforce")
    assert not is_allowed("/gateway/v1/../../workspaces", C.GATEWAY_ALLOWED_PREFIXES)
    assert not is_allowed("//mcp", C.GATEWAY_ALLOWED_PREFIXES)
    assert c.get("/mcpx").status_code == 404


def test_extra_prefixes():
    assert _client("enforce", ("/extra",)).get("/extra/x").status_code == 200


def test_report_passes_through_and_logs():
    with structlog.testing.capture_logs() as logs:
        r = _client("report").get("/workspaces/abc123/credentials?token=SECRET")
    assert r.status_code == 200
    ev = [e for e in logs if e["event"] == C.LOG_EVENT_NOT_ALLOWLISTED]
    assert len(ev) == 1
    assert ev[0]["method"] == "GET" and ev[0]["path_template"] == "/workspaces/*"
    assert "SECRET" not in str(ev[0]) and "token" not in str(ev[0])
    assert ev[0]["log_level"] == "info"


def test_report_does_not_log_allowlisted():
    with structlog.testing.capture_logs() as logs:
        _client("report").get("/mcp")
    assert not [e for e in logs if e["event"] == C.LOG_EVENT_NOT_ALLOWLISTED]


@pytest.mark.parametrize("path", PATHS)
def test_off_is_noop(path):
    with structlog.testing.capture_logs() as logs:
        assert _client("off").get(path).status_code == 200
    assert not logs


def test_path_template_redacts_identifiers():
    assert path_template("/share/9f8e7d6c5b4a39281706f5e4d3c2b1a09") == "/share/*"
    assert path_template("/guard/blocks/public/rcpt/tok") == "/guard/blocks/*"
    assert path_template("/docs") == "/docs"


def test_parse_mode(monkeypatch):
    assert parse_mode(None) == "off" and parse_mode("ENFORCE") == "enforce"
    assert parse_mode("bogus") == "off"


def test_allowlist_covers_real_gateway_and_mcp_routes():
    from app.main import app
    paths = app.openapi()["paths"]
    for p in paths:
        if p.startswith(("/gateway/", "/mcp")) and not p.startswith("/mcp-servers"):
            assert is_allowed(p, C.GATEWAY_ALLOWED_PREFIXES), p
    assert is_allowed("/.well-known/oauth-protected-resource/mcp", C.GATEWAY_ALLOWED_PREFIXES)
    for p in ("/workspaces/{workspace_id}/credentials", "/docs", "/openapi.json", "/redoc"):
        assert not is_allowed(p, C.GATEWAY_ALLOWED_PREFIXES)
