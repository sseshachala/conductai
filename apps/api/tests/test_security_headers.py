"""HSTS and nosniff on every response outside local; untouched locally."""
import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse, StreamingResponse

from app.core.config import settings
from app.middleware.security_headers import SecurityHeadersMiddleware


def _client():
    app = FastAPI()

    @app.get("/ok")
    async def ok():
        return {"ok": True}

    @app.get("/own")
    async def own():
        return PlainTextResponse("x", headers={"Strict-Transport-Security": "max-age=1"})

    @app.get("/stream")
    async def stream():
        async def gen():
            yield b"event: a\n\n"
            yield b"event: b\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    app.add_middleware(SecurityHeadersMiddleware)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.mark.asyncio
@pytest.mark.parametrize("env", ["production", "staging", "prod"])
async def test_headers_added_outside_local(monkeypatch, env):
    monkeypatch.setattr(settings, "environment", env)
    async with _client() as c:
        for path in ("/ok", "/missing", "/stream"):
            r = await c.get(path)
            assert r.headers["strict-transport-security"] == "max-age=63072000"
            assert r.headers["x-content-type-options"] == "nosniff"
        assert (await c.get("/stream")).text == "event: a\n\nevent: b\n\n"


@pytest.mark.asyncio
async def test_route_header_wins_and_not_duplicated(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    async with _client() as c:
        r = await c.get("/own")
        assert r.headers.get_list("strict-transport-security") == ["max-age=1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("env", ["local", "development"])
async def test_no_headers_locally(monkeypatch, env):
    monkeypatch.setattr(settings, "environment", env)
    async with _client() as c:
        r = await c.get("/ok")
        assert "strict-transport-security" not in r.headers
