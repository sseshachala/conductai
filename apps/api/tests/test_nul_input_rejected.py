"""NUL bytes in request input become 422 (and count for the probe limiter), not 500."""
import httpx
import pytest
from app.core.input_errors import is_nul_input_error, value_error_handler
from fastapi import FastAPI
from pydantic import BaseModel

PG_NUL = "A string literal cannot contain NUL (0x00) characters."


class Body(BaseModel):
    code: str


def _app():
    app = FastAPI()
    app.add_exception_handler(ValueError, value_error_handler)

    @app.post("/join")
    def join(body: Body):
        if "\x00" in body.code:
            raise ValueError(PG_NUL)  # what psycopg2 raises at execute time
        return {"ok": True}

    @app.get("/other")
    def other():
        raise ValueError("unrelated bug")

    return app


@pytest.mark.asyncio
async def test_nul_in_json_returns_422():
    t = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=t, base_url="http://t") as c:
        r = await c.post("/join", content=b'{"code":"ab\\u0000cd"}', headers={"content-type": "application/json"})
        assert r.status_code == 422 and "NUL" in r.json()["detail"]
        assert (await c.post("/join", json={"code": "abcd"})).status_code == 200


@pytest.mark.asyncio
async def test_other_value_errors_still_500():
    t = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=t, base_url="http://t") as c:
        assert (await c.get("/other")).status_code == 500


def test_detects_wrapped_driver_error():
    class Wrapped(Exception):
        def __init__(self, orig):
            self.orig = orig
    assert is_nul_input_error(Wrapped(ValueError(PG_NUL)))
    assert not is_nul_input_error(ValueError("x"))


def test_registered_on_real_app():
    from app.core.input_errors import value_error_handler as h
    from app.main import app
    assert app.exception_handlers.get(ValueError) is h
