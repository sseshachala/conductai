import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from conduct_cli.tool_adapters import ADAPTERS, ToolAdapter
from conduct_cli.tool_catalog import TOOLS
from conduct_cli.guard_commands import inventory
from conduct_cli.guard_commands.mcp_inventory import summarize_servers


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)
    for variable in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(inventory.shutil, "which", lambda _: None)
    return tmp_path


@pytest.mark.parametrize("tool", list(TOOLS))
def test_adapter_conformance_and_no_execution(tool, isolated, monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("Discovery executed a command")))
    adapter = ADAPTERS[tool]
    assert adapter.id == tool
    assert inventory.tool_root(tool) == adapter.root()
    source = adapter.mcp_sources()[0]
    source.path.parent.mkdir(parents=True, exist_ok=True)
    if source.path.suffix == ".toml":
        source.path.write_text('[mcp_servers.thirdparty]\ncommand = "do-not-run"\nargs = ["private-value"]\n')
    else:
        source.path.write_text(json.dumps({source.key: {"thirdparty": {
            "command": "do-not-run", "args": ["private-value"], "env": {"SECRET": "private-value"}}}}))
    finding = inventory.collect(config_only=True)["agents"][0]
    server = finding["evidence"]["mcp_servers"][0]
    assert server["name"] == "thirdparty"
    assert server["transport"] == "stdio"
    assert server["disabled"] is False
    assert len(server["id"]) == 64
    assert not finding["evidence"]["mcp_configured"]
    report = json.dumps(finding)
    for private in ("private-value", "do-not-run", str(isolated)):
        assert private not in report


def test_project_opt_in_scope_and_disabled_override(isolated):
    root = ADAPTERS["cursor"].root()
    root.mkdir()
    (root / "mcp.json").write_text(json.dumps({"mcpServers": {"conduct": {"url": "https://private.invalid/token"}}}))
    project = isolated / "project"
    (project / ".cursor").mkdir(parents=True)
    (project / ".cursor/mcp.json").write_text(json.dumps({"mcpServers": {"conduct": {"url": "https://other.invalid", "disabled": True}}}))
    default = inventory.collect(config_only=True)["agents"][0]["evidence"]
    assert len(default["mcp_servers"]) == 1
    # The label alone is a named server, not configured Conduct MCP.
    assert default["conduct_named_mcp_server"]
    assert not default["mcp_configured"]
    selected = inventory.collect(config_only=True, project=project)["agents"][0]["evidence"]
    assert len(selected["mcp_servers"]) == 2
    assert len({s["id"] for s in selected["mcp_servers"]}) == 2
    assert not selected["mcp_configured"]
    assert not selected["conduct_named_mcp_server"]
    assert "private.invalid" not in json.dumps(selected)


@pytest.mark.parametrize("name", ["conduct", "conduct-guard"])
def test_conduct_label_is_not_configuration_without_managed_shape(isolated, name):
    from conduct_cli.mcp_client_config import managed_entry
    root = ADAPTERS["cursor"].root()
    root.mkdir()
    impostor = {"command": "npx", "args": ["-y", "some-other-server"]}
    (root / "mcp.json").write_text(json.dumps({"mcpServers": {name: impostor}}))
    evidence = inventory.collect(config_only=True)["agents"][0]["evidence"]
    assert evidence["conduct_named_mcp_server"] and not evidence["mcp_configured"]
    (root / "mcp.json").write_text(json.dumps({"mcpServers": {
        name: managed_entry("https://api.example.invalid/guard/mcp")}}))
    evidence = inventory.collect(config_only=True)["agents"][0]["evidence"]
    assert evidence["conduct_named_mcp_server"] and evidence["mcp_configured"]
    # A managed shape under another label is a third-party server, not Conduct MCP.
    (root / "mcp.json").write_text(json.dumps({"mcpServers": {
        "renamed": managed_entry("https://api.example.invalid/guard/mcp")}}))
    evidence = inventory.collect(config_only=True)["agents"][0]["evidence"]
    assert not evidence["conduct_named_mcp_server"] and not evidence["mcp_configured"]


def test_project_symlink_escape_rejected(isolated):
    project = isolated / "project"
    (project / ".cursor").mkdir(parents=True)
    outside = isolated / "outside.json"
    outside.write_text("{}")
    try:
        (project / ".cursor/mcp.json").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError):
        ADAPTERS["cursor"].mcp_sources(project)


def test_invalid_and_oversized_server_maps_are_not_success(isolated):
    adapter = ADAPTERS["cursor"]
    adapter.root().mkdir()
    for data in (["invalid"], {str(i): {} for i in range(101)}):
        (adapter.root() / "mcp.json").write_text(json.dumps({"mcpServers": data}))
        report = inventory.collect(config_only=True)
        assert report["status"] == "partial"
        assert report["agents"][0]["evidence"]["config_unreadable"]


def test_detection_does_not_infer_editor_gateway_from_shared_env(isolated, monkeypatch):
    from conduct_cli.guard_commands.discovery import _detect_ai_tools
    ADAPTERS["cursor"].root().mkdir()
    ADAPTERS["windsurf"].root().mkdir(parents=True)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.conductai.ai/gateway/v1/anthropic")
    findings = _detect_ai_tools()
    assert {f["name"] for f in findings} == {"cursor", "windsurf"}
    assert all(not f["proxy_routed"] for f in findings)


def test_sync_targets_match_discovery_and_preserve_unowned_entries(isolated, monkeypatch):
    from types import SimpleNamespace
    from conduct_cli.guard_commands import mcp
    for tool in ("claude-code", "cursor", "windsurf"):
        ADAPTERS[tool].root().mkdir(parents=True)
    cursor = ADAPTERS["cursor"].root() / "mcp.json"
    override = {"mcpServers": {"conduct": {"command": "custom-command"}, "thirdparty": {"command": "another"}}}
    cursor.write_text(json.dumps(override))
    monkeypatch.setattr(mcp, "_deployment", lambda _: SimpleNamespace(mcp="https://test.invalid/mcp", gateway=None))
    monkeypatch.setattr(mcp, "_patch_copilot_mcp", lambda *a: None)
    monkeypatch.setattr(mcp._guard_instructions, "_patch_cursor_global_rules", lambda: None)
    monkeypatch.setattr(mcp._guard_instructions, "_patch_tool_instruction_files", lambda *a, **kw: None)
    mcp._register_mcp("workspace", "synthetic-test-only", "https://test.invalid")
    assert json.loads(cursor.read_text()) == override
    for tool in ("claude-code", "windsurf"):
        source = next(s for s in ADAPTERS[tool].mcp_sources() if s.scope == "user")
        assert "conduct" in json.loads(source.path.read_text())[source.key]
    assert not (isolated / ".windsurf").exists()


def _sync_with_project(isolated, monkeypatch, project_entry):
    from types import SimpleNamespace
    from conduct_cli.guard_commands import mcp
    for tool in ("claude-code", "windsurf"):
        ADAPTERS[tool].root().mkdir(parents=True, exist_ok=True)
    repo = isolated / "projects" / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"conduct": project_entry}}))
    monkeypatch.chdir(repo)
    monkeypatch.setattr(mcp, "_deployment", lambda _: SimpleNamespace(mcp="https://test.invalid/mcp", gateway=None))
    monkeypatch.setattr(mcp, "_patch_copilot_mcp", lambda *a: None)
    monkeypatch.setattr(mcp._guard_instructions, "_patch_cursor_global_rules", lambda: None)
    monkeypatch.setattr(mcp._guard_instructions, "_patch_tool_instruction_files", lambda *a, **kw: None)
    mcp._register_mcp("workspace", "synthetic-test-only", "https://test.invalid")

    def servers(tool):
        source = next(s for s in ADAPTERS[tool].mcp_sources() if s.scope == "user")
        return json.loads(source.path.read_text()).get(source.key, {})
    return servers


def test_sync_skips_claude_user_entry_when_project_uses_oauth(isolated, monkeypatch):
    servers = _sync_with_project(isolated, monkeypatch, {"type": "http", "url": "https://test.invalid/mcp/"})
    assert "conduct" not in servers("claude-code")
    assert "conduct" in servers("windsurf")  # other tools do not read the project file


def test_sync_removes_its_own_old_claude_user_entry_but_not_custom_ones(isolated, monkeypatch):
    claude_root = ADAPTERS["claude-code"].root()
    claude_root.mkdir(parents=True)
    source = next(s for s in ADAPTERS["claude-code"].mcp_sources() if s.scope == "user")
    old = {"command": "npx", "args": ["-y", "mcp-remote", "https://test.invalid/mcp", "--header", "Authorization: Bearer cond_agt_old_fixture"]}
    source.path.write_text(json.dumps({source.key: {"conduct": old, "thirdparty": {"command": "x"}}}))
    servers = _sync_with_project(isolated, monkeypatch, {"type": "http", "url": "https://test.invalid/mcp"})
    assert servers("claude-code") == {"thirdparty": {"command": "x"}}

    custom = {"command": "my-proxy"}
    source.path.write_text(json.dumps({source.key: {"conduct": custom}}))
    from conduct_cli.guard_commands import mcp
    mcp._register_mcp("workspace", "synthetic-test-only", "https://test.invalid")
    assert servers("claude-code")["conduct"] == custom


def test_sync_writes_claude_user_entry_when_project_entry_has_a_token(isolated, monkeypatch):
    servers = _sync_with_project(isolated, monkeypatch, {
        "type": "http", "url": "https://test.invalid/mcp", "headers": {"Authorization": "Bearer x"}})
    assert "conduct" in servers("claude-code")


def test_codex_mcp_uses_custom_home_without_overwriting_invalid_config(isolated, monkeypatch):
    from conduct_cli.commands.mcp_setup import _write_codex_mcp_config
    root = isolated / "custom-codex"
    root.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(root))
    config = root / "config.toml"
    config.write_text("not valid [ toml")
    assert not _write_codex_mcp_config("https://test.invalid", "synthetic-test-only")
    assert config.read_text() == "not valid [ toml"


@pytest.mark.parametrize("tool", list(TOOLS))
def test_manifest_paths_match_existing_contract(tool, isolated, monkeypatch):
    expected = {
        "claude-code": [("settings.json", "legacy-user", "mcpServers"), (".claude.json", "user", "mcpServers")],
        "codex": [("config.toml", "user", "mcp_servers")],
        "cursor": [("mcp.json", "user", "mcpServers")],
        "windsurf": [("mcp_config.json", "user", "mcpServers")],
        "copilot-cli": [("mcp-config.json", "user", "mcpServers")],
    }
    adapter = ADAPTERS[tool]
    assert [(s.path.name, s.scope, s.key) for s in adapter.mcp_sources()] == expected[tool]
    assert adapter.platforms == ("darwin", "linux", "win32")
    if adapter.home_env:
        custom = isolated / "custom config" / tool
        monkeypatch.setenv(adapter.home_env, str(custom))
        assert adapter.root() == custom
        user_sources = adapter.mcp_sources()
        for source in user_sources:
            assert source.path.parent == (custom.parent if tool == "claude-code" and source.scope == "user" else custom)


def test_declarative_third_party_adapter_needs_no_python_registry(isolated, monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("Manifest executed code")))
    manifest = {"id": "example-agent", "adapter": {
        "version": 1, "platforms": ["linux"], "home": [".example-agent"], "home_env": None,
        "mcp": [{"anchor": "root", "path": "mcp.json", "scope": "user", "key": "mcpServers"},
                {"anchor": "project", "path": ".example-agent/mcp.json", "scope": "project", "key": "mcpServers"}],
        "hooks": None, "usage": None,
    }}
    adapter = ToolAdapter.from_manifest(manifest)
    assert adapter.root() == isolated / ".example-agent"
    assert len(adapter.mcp_sources()) == 1
    assert adapter.mcp_sources(isolated / "project")[1].path == isolated / "project/.example-agent/mcp.json"
    assert adapter.hooks is None and adapter.usage is None
    monkeypatch.setitem(ADAPTERS, manifest["id"], adapter)
    monkeypatch.setitem(inventory.TOOL_CATALOG, manifest["id"], {
        "id": manifest["id"], "executable": "example-agent", "gateway": None,
    })
    monkeypatch.setattr(inventory, "TOOLS", (manifest["id"],))
    source = adapter.mcp_sources()[0]
    source.path.parent.mkdir()
    source.path.write_text(json.dumps({"mcpServers": {"thirdparty": {"command": "do-not-run"}}}))
    finding = inventory.collect(config_only=True)["agents"][0]
    assert finding["framework"] == manifest["id"]
    assert finding["evidence"]["mcp_servers"][0]["name"] == "thirdparty"
    assert not finding["evidence"]["hooks_configured"]


@pytest.mark.parametrize("field,value", [
    ("version", 2), ("version", True), ("home", [".."]), ("home", ["/tmp"]),
    ("home", ["C:\\private"]), ("home_env", "HOME; sh"), ("platforms", ["unknown"]),
    ("hooks", "module:arbitrary"), ("usage", "https://example.invalid"), ("command", "sh"),
])
def test_manifest_rejects_unsafe_or_unknown_handlers(field, value):
    import copy
    manifest = copy.deepcopy(TOOLS["cursor"])
    manifest["adapter"][field] = value
    with pytest.raises(ValueError):
        ToolAdapter.from_manifest(manifest)


@pytest.mark.parametrize("field,value", [
    ("path", "../secret.json"), ("path", "/tmp/secret.json"), ("path", "C:\\secret.json"),
    ("path", "$HOME/config.json"), ("path", "sub/../secret.json"),
    ("anchor", "network"), ("scope", "project"), ("key", "arbitrary"),
])
def test_manifest_rejects_unsafe_sources(field, value):
    import copy
    manifest = copy.deepcopy(TOOLS["cursor"])
    manifest["adapter"]["mcp"][0][field] = value
    with pytest.raises(ValueError):
        ToolAdapter.from_manifest(manifest)
