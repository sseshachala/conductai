"""Member expansion applies the resource authorization to every returned workspace."""
from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from structlog.testing import capture_logs

from app.core import auth
from app.core.config import settings
from app.core.database import get_db
from app.routers import projects_members
from app.routers.projects_core import MemberWorkspaceOut
from app.routers.projects_members_constants import MEMBERS_MANAGE_PERMISSION

ACTIVE = "11111111-1111-4111-8111-111111111111"
UNRELATED = "22222222-2222-4222-8222-222222222222"
READ_ONLY = "33333333-3333-4333-8333-333333333333"
SHARED = "44444444-4444-4444-8444-444444444444"
OWNED = "55555555-5555-4555-8555-555555555555"
MANAGER = "visibility-manager"
MEMBER = "visibility-member"
OUTSIDER = "visibility-outsider"
HIDDEN_NAME = "synthetic-private-workspace-canary"
JOINED_AT = "2026-12-11T00:00:00+00:00"
PATH = "/projects/{project_id}/members/{clerk_user_id}/workspaces"


@pytest.fixture
def database():
    # Some suites replace ``sqlalchemy.create_engine`` with a wrapper that drops
    # ``connect_args``; a creator keeps the connection usable from the TestClient
    # worker thread regardless of that global patch.
    engine = create_engine(
        "sqlite+pysqlite://",
        creator=lambda: sqlite3.connect(":memory:", check_same_thread=False),
        poolclass=StaticPool,
    )
    with Session(engine) as db:
        for statement in (
            "CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, owner_id TEXT)",
            "CREATE TABLE workspace_users (workspace_id TEXT, clerk_user_id TEXT, "
            "role TEXT, joined_at TEXT)",
            "CREATE TABLE roles (id INTEGER PRIMARY KEY, name TEXT, workspace_id TEXT)",
            "CREATE TABLE permissions (id INTEGER PRIMARY KEY, name TEXT)",
            "CREATE TABLE role_permissions (role_id INTEGER, permission_id INTEGER)",
        ):
            db.execute(text(statement))
        db.execute(text("INSERT INTO roles VALUES (1, 'admin', NULL), (2, 'viewer', NULL)"))
        db.execute(text("INSERT INTO permissions VALUES (1, :permission)"),
                   {"permission": MEMBERS_MANAGE_PERMISSION})
        db.execute(text("INSERT INTO role_permissions VALUES (1, 1)"))
        for workspace in (ACTIVE, UNRELATED, READ_ONLY, SHARED, OWNED):
            db.execute(text("INSERT INTO workspaces VALUES (:id, :name, :owner)"), {
                "id": workspace,
                "name": HIDDEN_NAME if workspace in (UNRELATED, READ_ONLY) else workspace,
                "owner": MANAGER if workspace == OWNED else "other-owner",
            })
            db.execute(text(
                "INSERT INTO workspace_users VALUES (:ws, :uid, 'developer', :joined)"
            ), {"ws": workspace, "uid": MEMBER, "joined": JOINED_AT})
        for workspace, role in ((ACTIVE, "admin"), (READ_ONLY, "viewer"), (SHARED, "admin")):
            db.execute(text(
                "INSERT INTO workspace_users VALUES (:ws, :uid, :role, :joined)"
            ), {"ws": workspace, "uid": MANAGER, "role": role, "joined": JOINED_AT})
        db.execute(text(
            "INSERT INTO workspace_users VALUES (:ws, :uid, 'developer', :joined)"
        ), {"ws": UNRELATED, "uid": OUTSIDER, "joined": JOINED_AT})
        db.commit()
        yield db
    engine.dispose()


@pytest.fixture
def client(database, monkeypatch, real_require_permission):
    monkeypatch.setattr(settings, "auth_mode", "clerk")
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(auth, "_verify_console_token", lambda _token, _db: {"sub": MANAGER})
    application = FastAPI()
    application.add_api_route(
        PATH, projects_members.get_member_workspaces,
        response_model=list[MemberWorkspaceOut], methods=["GET"],
    )
    # The repository conftest installs a permissive factory during router import.
    # Replace that captured dependency with the actual canonical permission path.
    route = application.routes[-1]
    permission = next(dep.call for dep in route.dependant.dependencies if dep.name == "_")
    application.dependency_overrides[permission] = auth.require_permission(MEMBERS_MANAGE_PERMISSION)
    # Other suites purge app.core.database from sys.modules, so the ``get_db``
    # imported above can differ from the one the route and auth dependencies
    # captured. Override every identity the app can resolve.
    for dependency in {get_db, auth.get_db, projects_members.get_db}:
        application.dependency_overrides[dependency] = lambda: database
    with TestClient(application, raise_server_exceptions=False) as value:
        yield value


def _get(client, *, project_id=ACTIVE, member=MEMBER, token="synthetic-console-token"):
    return client.get(
        PATH.format(project_id=project_id, clerk_user_id=member),
        headers={"X-Workspace-Id": ACTIVE, "Authorization": f"Bearer {token}"},
    )


def test_returns_only_workspaces_with_real_membership_management_permission(client):
    response = _get(client)

    assert response.status_code == 200
    assert {row["id"] for row in response.json()} == {ACTIVE, SHARED, OWNED}
    assert HIDDEN_NAME not in response.text
    assert UNRELATED not in response.text
    assert READ_ONLY not in response.text


def test_unrelated_subject_cannot_be_enumerated_even_if_they_exist_elsewhere(client):
    response = _get(client, member=OUTSIDER)

    assert response.status_code == 404
    assert response.json() == {"detail": "Member not found"}
    assert HIDDEN_NAME not in response.text


def test_unknown_subject_has_same_safe_result_as_unrelated_subject(client):
    assert _get(client, member="missing-subject").json() == _get(client, member=OUTSIDER).json()
    assert _get(client, member="missing-subject").status_code == 404


def test_project_path_cannot_override_authenticated_workspace(client):
    response = _get(client, project_id=UNRELATED)

    assert response.status_code == 404
    assert response.json() == {"detail": "Project not found"}


def test_denied_source_permission_uses_real_rbac(client, database):
    database.execute(text(
        "UPDATE workspace_users SET role = 'viewer' WHERE workspace_id = :ws AND clerk_user_id = :uid"
    ), {"ws": ACTIVE, "uid": MANAGER})
    database.commit()

    response = _get(client)

    assert response.status_code == 403
    assert response.json() == {"detail": f"Permission denied: {MEMBERS_MANAGE_PERMISSION}"}
    assert HIDDEN_NAME not in response.text


def test_role_revocation_is_reflected_without_cached_membership_leaks(client, database):
    assert SHARED in {row["id"] for row in _get(client).json()}
    database.execute(text(
        "UPDATE workspace_users SET role = 'viewer' WHERE workspace_id = :ws AND clerk_user_id = :uid"
    ), {"ws": SHARED, "uid": MANAGER})
    database.commit()

    response = _get(client)

    assert response.status_code == 200
    assert SHARED not in {row["id"] for row in response.json()}


def test_removed_destination_membership_is_hidden(client, database):
    database.execute(text(
        "DELETE FROM workspace_users WHERE workspace_id = :ws AND clerk_user_id = :uid"
    ), {"ws": SHARED, "uid": MANAGER})
    database.commit()

    response = _get(client)

    assert response.status_code == 200
    assert SHARED not in response.text


def test_removed_source_membership_denies_before_any_result(client, database):
    database.execute(text(
        "DELETE FROM workspace_users WHERE workspace_id = :ws AND clerk_user_id = :uid"
    ), {"ws": ACTIVE, "uid": MANAGER})
    database.commit()

    response = _get(client)

    assert response.status_code == 403
    assert HIDDEN_NAME not in response.text


@pytest.mark.parametrize("token", ["cond_agt_synthetic-access", "cond_api_synthetic-access"])
def test_workspace_bound_credentials_cannot_expand_to_other_workspaces(client, monkeypatch, token):
    monkeypatch.setattr(auth, "_resolve_agent_token", lambda _token, _db: (
        SimpleNamespace(workspace_id=ACTIVE, token_type="cli"), MANAGER,
    ))

    response = _get(client, token=token)

    assert response.status_code == 200
    assert {row["id"] for row in response.json()} == {ACTIVE}


def test_expired_auth_during_expansion_fails_instead_of_returning_partial_data(client, monkeypatch):
    calls = 0

    def verify(_token, _db):
        nonlocal calls
        calls += 1
        return {"sub": MANAGER} if calls <= 2 else None

    monkeypatch.setattr(auth, "_verify_console_token", verify)

    response = _get(client)

    assert response.status_code == 401
    assert HIDDEN_NAME not in response.text
    assert MEMBER not in response.text


def test_listing_is_read_only_and_diagnostics_exclude_sensitive_rows(client, database):
    statements = []

    def record(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    event.listen(database.bind, "before_cursor_execute", record)
    try:
        with capture_logs() as logs:
            response = _get(client)
    finally:
        event.remove(database.bind, "before_cursor_execute", record)

    assert response.status_code == 200
    assert statements and all(statement.lstrip().startswith("SELECT") for statement in statements)
    assert HIDDEN_NAME not in json.dumps(logs)
    assert "synthetic-console-token" not in json.dumps(logs)
    assert logs[-1]["event"] == "projects.member_workspaces_listed"
    assert logs[-1]["visible_workspace_count"] == 3


def test_unauthenticated_listing_is_rejected(client):
    response = client.get(PATH.format(project_id=ACTIVE, clerk_user_id=MEMBER))

    assert response.status_code == 401
    assert HIDDEN_NAME not in response.text
