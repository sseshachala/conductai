"""#2688: hook summaries are redacted on the machine before journaling or upload."""
import base64
import json

from conduct_cli.hooks import base
from conduct_cli.hooks.summary_redaction import redact_text

AWS = "AKIA" + "Q" * 16
ANTHROPIC = "sk-ant-" + "api03-" + "Z" * 32
GITHUB = "ghp_" + "a" * 36


def _decode(encoded: str) -> str:
    return base64.urlsafe_b64decode(encoded.encode()).decode()


def test_encoded_summary_never_carries_a_raw_secret():
    command = f"curl -H 'x: 1' https://example.test --data '{AWS} {ANTHROPIC} {GITHUB}'"
    summary = _decode(base._encoded_summary({"command": command}))
    for canary in (AWS, ANTHROPIC, GITHUB):
        assert canary not in summary
    assert "[REDACTED" in summary and "curl" in summary  # safe context is kept


def test_secret_straddling_the_truncation_boundary_is_not_left_as_a_prefix():
    padded = {"command": "x" * 150 + " " + AWS}
    assert "AKIAQ" not in base._safe_summary(padded)


def test_keyword_context_values_are_redacted_and_plain_text_is_not():
    assert redact_text("password=hunter2hunter2") == "password=[REDACTED]"
    assert redact_text("ls -la /tmp") == "ls -la /tmp"


def test_journal_payload_holds_no_raw_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    payload = {"input_summary": base._encoded_summary({"command": f"export K={AWS}"}),
               "input_summary_encoding": "base64url"}
    assert AWS not in json.dumps(payload) and AWS not in _decode(payload["input_summary"])
