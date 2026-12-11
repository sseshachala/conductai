"""Migrate only Conduct-owned credential copies, preserving other integrations."""

import json
from pathlib import Path

import pytest
from conduct_cli.commands import shared
from conduct_cli.local_scan.scanner import scan
from conduct_cli.mcp_client_config import dynamic_entry
from conduct_cli.mcp_hardening import harden
from conduct_cli.tool_adapters import ADAPTERS
from conduct_cli.tool_config import edit_document

TOKEN = "cond_agt_synthetic_migration_canary"
ENDPOINT = "https://fixture.invalid/mcp"


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    store = tmp_path / ".conduct/config.json"
    store.parent.mkdir()
    store.write_text(
        json.dumps({"api_url": "https://fixture.invalid", "agent_token": TOKEN})
    )
    store.chmod(0o600)
    monkeypatch.setattr(shared, "CONFIG_PATH", store)
    paths = []
    for tool in ("claude-code", "codex", "cursor", "copilot-cli"):
        adapter = ADAPTERS[tool]
        adapter.root().mkdir(parents=True, exist_ok=True)
        source = next(
            source for source in adapter.mcp_sources() if source.scope == "user"
        )
        with edit_document(source.path) as document:
            document[source.key] = {
                "conduct": {
                    "command": "npx",
                    "args": [
                        "-y",
                        "mcp-remote",
                        ENDPOINT,
                        "--header",
                        "Authorization: Bearer " + TOKEN,
                    ],
                    "enabled": True,
                },
                "other": {"command": "never-run", "args": ["keep-me"]},
            }
        paths.append((tool, source))
    return store, paths


def test_preview_has_no_mutations_or_secret_output(configured):
    store, paths = configured
    before = {source.path: source.path.read_bytes() for _, source in paths}
    original_store = store.read_bytes()
    preview = harden()
    assert sum(entry["credential_copies_removed"] for entry in preview["entries"]) == 4
    assert TOKEN not in json.dumps(preview)
    assert not preview["restart_required"]
    assert before == {source.path: source.path.read_bytes() for _, source in paths}
    assert store.read_bytes() == original_store


def test_apply_removes_redundant_copies_and_is_idempotent(configured):
    store, paths = configured
    original_store = store.read_bytes()
    findings = scan().findings
    # The legacy entry also launches an unpinned bridge package (MCP-004).
    assert [f.rule_id.value for f in findings].count("MCP-001") == 4
    assert {f.rule_id.value for f in findings} == {"MCP-001", "MCP-004"}
    result = harden(apply=True)
    assert result["restart_required"]
    assert not result["issues"]
    for _, source in paths:
        assert TOKEN not in source.path.read_text()
        with edit_document(source.path) as document:
            assert dynamic_entry(document[source.key]["conduct"], ENDPOINT)
            assert document[source.key]["conduct"]["enabled"] is True
            assert document[source.key]["other"] == {
                "command": "never-run",
                "args": ["keep-me"],
            }
    assert store.read_bytes() == original_store
    assert not scan().findings
    assert not harden(apply=True)["entries"]


def test_oauth_and_custom_registration_are_preserved(configured):
    _, paths = configured
    source = paths[0][1]
    with edit_document(source.path) as document:
        document[source.key]["conduct"] = {"type": "http", "url": ENDPOINT}
    before = source.path.read_bytes()
    harden(apply=True)
    assert source.path.read_bytes() == before


def test_other_deployment_is_not_rebound_or_migrated(configured):
    _, paths = configured
    source = paths[0][1]
    with edit_document(source.path) as document:
        document[source.key]["conduct"]["args"][2] = "https://different.invalid/mcp"
    before = source.path.read_bytes()
    harden(apply=True)
    assert source.path.read_bytes() == before
