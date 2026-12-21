"""Disposable Postgres schema with the columns Phase 1 rules read.

Uses DATABASE_URL; skips when no Postgres is reachable (the suite default is a
placeholder URL).
"""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from datetime import datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

_DDL = (
    """CREATE TABLE workspaces (id uuid PRIMARY KEY, name varchar(255) NOT NULL,
       owner_id text, plan varchar(50) NOT NULL DEFAULT 'free', created_at timestamptz NOT NULL)""",
    """CREATE TABLE guard_audit_events (id uuid PRIMARY KEY, workspace_id uuid NOT NULL,
       source varchar(20) NOT NULL, decision varchar(20) NOT NULL, rule_id varchar(100),
       cost_usd_after double precision, agent_identity_id varchar(36), ts timestamptz NOT NULL)""",
    "CREATE INDEX ix_gae_ws_source_ts ON guard_audit_events (workspace_id, source, ts)",
)


@pytest.fixture(name="pg")
def pg_fixture():
    url = os.environ.get("DATABASE_URL", "")
    try:
        admin = create_engine(url)
        with admin.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        pytest.skip("Postgres not reachable")
    schema = "gk_phase1_" + uuid.uuid4().hex[:12]
    with admin.begin() as c:
        c.execute(CreateSchema(schema))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as c:
            for ddl in _DDL:
                c.execute(text(ddl))
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as c:
            c.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def factory(engine):
    @contextmanager
    def _f():
        with Session(engine) as s:
            yield s
    return _f


def add_workspace(engine, *, name: str, created_at: datetime, plan: str = "free_trial") -> str:
    ws = str(uuid.uuid4())
    with engine.begin() as c:
        c.execute(text("INSERT INTO workspaces (id, name, plan, created_at) VALUES (:id, :n, :p, :t)"),
                  {"id": ws, "n": name, "p": plan, "t": created_at})
    return ws


def add_events(engine, ws: str, times: list[datetime], *, cost: float = 0.0, agent: str | None = None,
               rule_id: str | None = None, decision: str = "allowed") -> None:
    with engine.begin() as c:
        c.execute(text("""INSERT INTO guard_audit_events
            (id, workspace_id, source, decision, rule_id, cost_usd_after, agent_identity_id, ts)
            VALUES (:id, :ws, 'gateway', :d, :r, :c, :a, :t)"""),
            [{"id": str(uuid.uuid4()), "ws": ws, "d": decision, "r": rule_id, "c": cost, "a": agent, "t": t}
             for t in times])
