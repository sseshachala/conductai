"""Real module entry point under process/network/write denial and synthetic homes."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CANARY = "synthetic-private-canary-do-not-emit"
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
TIMEOUT_SECONDS = 20

# The audit hook observes attempts even if product code catches the resulting error.
BOOTSTRAP = r"""
import os
from pathlib import Path
import runpy
import sys

fixture_home = Path(sys.argv[1])
Path.home = classmethod(lambda cls: fixture_home)
sys.argv = ["conduct"] + sys.argv[2:]
violations = []

def audit(event, args):
    if event.startswith("socket.") or event in (
        "subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.mkdir",
        "os.remove", "os.rmdir", "os.rename", "os.symlink", "os.link", "os.truncate", "os.chmod",
    ):
        violations.append(event)
        raise RuntimeError("Forbidden scan side effect")
    if event == "open":
        path, mode, flags = args
        if isinstance(path, (str, bytes, os.PathLike)) and str(fixture_home / ".conduct") in os.fsdecode(path):
            violations.append("account_access")
            raise RuntimeError("Forbidden account access")
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            violations.append("write")
            raise RuntimeError("Forbidden scan write")

sys.addaudithook(audit)
try:
    runpy.run_module("conduct_cli.main", run_name="__main__")
    code = 0
except SystemExit as exc:
    code = exc.code
if violations:
    sys.stderr.write("Forbidden side effect: " + ",".join(violations))
    code = 97
if any(name in sys.modules for name in ("conduct_cli.application", "conduct_cli.log_util", "conduct_cli.scan_sync")):
    sys.stderr.write("Loaded authenticated startup or telemetry")
    code = 98
raise SystemExit(code)
"""


def run_scan(tmp_path, args, content=None, path=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    if content is not None:
        cursor = home / ".cursor"
        cursor.mkdir(exist_ok=True)
        (cursor / "mcp.json").write_text(content, encoding="utf-8")
    account = home / ".conduct"
    account.mkdir(exist_ok=True)
    (account / "config.json").write_text(
        json.dumps({"agent_token": CANARY, "workspace_id": CANARY})
    )
    environment = os.environ.copy()
    for key in (
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "COPILOT_HOME",
        "CI",
        "CONDUCT_NO_AUTOUPDATE",
    ):
        environment.pop(key, None)
    environment["PYTHONPATH"] = str(SOURCE_ROOT)
    if path is not None:
        environment["PATH"] = str(path)
    before = {
        str(p.relative_to(home)): p.read_bytes() for p in home.rglob("*") if p.is_file()
    }
    result = subprocess.run(
        [sys.executable, "-B", "-c", BOOTSTRAP, str(home), *args],
        env=environment,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )
    after = {
        str(p.relative_to(home)): p.read_bytes() for p in home.rglob("*") if p.is_file()
    }
    assert before == after
    assert CANARY not in result.stdout + result.stderr
    assert str(home) not in result.stdout + result.stderr
    return result


@pytest.mark.parametrize("format", ["text", "json", "markdown"])
def test_real_entrypoint_needs_no_account_network_processes_or_writes(tmp_path, format):
    result = run_scan(
        tmp_path,
        ["scan", "--format", format, "--verbose"],
        json.dumps(
            {
                "mcpServers": {
                    CANARY: {
                        "command": CANARY,
                        "args": ["--token", CANARY],
                        "env": {"API_KEY": CANARY},
                    }
                }
            }
        ),
    )
    assert result.returncode == 0, result.stderr
    events = [json.loads(line) for line in result.stderr.splitlines()]
    assert [event["event"] for event in events] == [
        "local_scan_started",
        "local_scan_completed",
    ]
    if format == "json":
        payload = json.loads(result.stdout)
        assert payload["account_linked"] is False
        assert payload["installation_id"] is None
        assert payload["status"] == "complete"
        assert len(payload["findings"]) == 1
        assert payload["scan_id"] == events[0]["scan_id"] == events[1]["scan_id"]
        assert payload["protection_guidance"][0]["command"] == "conduct login --no-sync"
        assert payload["findings"][0]["fix"]["automatic"] is False
        assert payload["assessment"]["coverage"] == "complete"
    elif format == "markdown":
        assert "## Assessment summary" in result.stdout
        assert "Manual fix (not applied by this scan):" in result.stdout
    else:
        assert "Credential stored directly" in result.stdout
        assert "conduct guard tool setup --tool <tool>" in result.stdout
        assert "Not yet set up: cursor" in result.stdout
        assert "enforcement remains unverified" in result.stdout


def test_parse_failure_is_offline_and_does_not_repeat_untrusted_input(tmp_path):
    result = run_scan(tmp_path, ["scan", f"--token={CANARY}"])
    assert result.returncode == 2
    assert "Invalid scan arguments" in result.stderr
    assert not result.stdout


def test_global_options_cannot_turn_scan_into_online_startup(tmp_path):
    result = run_scan(
        tmp_path, ["--server", f"https://{CANARY}.invalid", "scan", "--format", "json"]
    )
    assert result.returncode == 2
    assert "Invalid scan arguments" in result.stderr


def test_partial_result_is_not_a_successful_clean_scan(tmp_path):
    result = run_scan(tmp_path, ["scan", "--format", "json"], f'{{"{CANARY}": invalid')
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "partial"
    assert payload["issues"][0]["code"] == "config_unreadable"
    assert json.loads(result.stderr)["level"] == "warning"


def test_optional_ci_exit_distinguishes_findings_from_collection_failure(tmp_path):
    result = run_scan(
        tmp_path,
        ["scan", "--format", "json", "--fail-on-findings"],
        '{"mcpServers":{"example":{"url":"http://remote.invalid/mcp"}}}',
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "complete"


def test_scan_help_does_not_start_the_online_application(tmp_path):
    result = run_scan(tmp_path, ["scan", "--help"])
    assert result.returncode == 0
    assert "--project" in result.stdout
    assert not result.stderr


def test_shared_codex_evidence_uses_real_offline_entrypoint(tmp_path):
    # A fixture executable proves presence detection without permitting execution.
    binaries = tmp_path / "bin"
    binaries.mkdir()
    # Windows resolves commands only through PATHEXT extensions.
    name, body = (
        ("codex.cmd", "@exit /b 99\r\n")
        if sys.platform == "win32"
        else ("codex", "#!/bin/sh\nexit 99\n")
    )
    (binaries / name).write_text(body, encoding="utf-8")
    (binaries / name).chmod(0o755)
    codex = tmp_path / "home/.codex"
    codex.mkdir(parents=True)
    (codex / "config.toml").write_text(
        '[mcp_servers.example]\ncommand = "do-not-execute"\n', encoding="utf-8"
    )
    result = run_scan(tmp_path, ["scan", "--format", "json"], path=binaries)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    subject, = payload["subjects"]
    assert str(tmp_path) not in result.stdout
    assert subject["configuration_status"] == "detected"
    surfaces = {surface["surface"]: surface for surface in subject["surfaces"]}
    assert set(surfaces) == {"codex-cli", "codex-desktop"}
    assert surfaces["codex-cli"]["installation_status"] == "found"
    assert all(surface["runtime_status"] == "not_assessed" for surface in surfaces.values())
    assert subject["home_location"] == "default" and subject["home_variable"] is None
    assert subject["runtime_status"] == subject["version_status"] == "not_assessed"
    assert subject["effective_configuration_status"] == "not_assessed"
    assert subject["configuration_sources"] == [
        {"source": "config.toml", "scope": "user", "status": "parsed"}
    ]


def test_configuration_evidence_is_visible_in_text_report(tmp_path):
    result = run_scan(tmp_path, ["scan"], "{}")
    assert result.returncode == 0, result.stderr
    assert "cursor: detected; runtime: not assessed; version: not assessed" in result.stdout
    assert "user / ~/.cursor/mcp.json: parsed" in result.stdout
    assert "    cursor: installation " in result.stdout
    assert "; running not assessed" in result.stdout


def test_unexpected_failure_uses_safe_report_and_stderr(tmp_path, monkeypatch, capsys):
    from conduct_cli.local_scan import cli

    def fail(*args, **kwargs):
        raise RuntimeError(CANARY)

    monkeypatch.setattr(cli, "scan", fail)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--format", "json"])
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert CANARY not in captured.out + captured.err
    assert json.loads(captured.out)["status"] == "failed"
    assert json.loads(captured.out)["issues"][0]["code"] == "scan_failed"
    events = [json.loads(line) for line in captured.err.splitlines()]
    assert events[0]["event"] == "local_scan_failed"
    assert events[0]["level"] == "error"


def test_mcp_inventory_is_passive_through_real_entrypoint(tmp_path):
    # Configured commands and endpoints would fail the audit hook if launched or contacted.
    result = run_scan(
        tmp_path,
        ["scan", "--format", "json"],
        json.dumps(
            {
                "mcpServers": {
                    CANARY: {"command": sys.executable, "args": ["-c", CANARY]},
                    "remote": {
                        "type": "sse",
                        "url": f"https://{CANARY}.invalid/sse",
                        "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
                    },
                }
            }
        ),
    )
    assert result.returncode == 0, result.stderr
    local, remote = json.loads(result.stdout)["mcp_servers"]
    assert local["transport"] == "stdio" and local["launcher"] in ("python", "python3")
    assert remote["transport"] == "sse"
    assert remote["auth_evidence"] == ["header_reference"]
    for server in (local, remote):
        assert server["tools_status"] == server["runtime_status"] == "not_assessed"
        assert server["tool_permissions"]["status"] == "not_assessed"
    assert "MCP_TOKEN" not in result.stdout


def test_default_scan_stays_offline_after_opting_in_to_sync(tmp_path):
    """Consent for `conduct scan sync` never turns plain `conduct scan` into an upload (#2697)."""
    home = tmp_path / "home"
    (home / ".conduct").mkdir(parents=True)
    (home / ".conduct" / "scan-sync.json").write_text(
        json.dumps({"version": 1, "consent": {"workspace_id": CANARY, "fields_version": 1}})
    )
    for args in (["scan"], ["scan", "--format", "json"]):
        result = run_scan(tmp_path, args)
        assert result.returncode == 0, result.stderr  # 98 if the sync module were even imported
