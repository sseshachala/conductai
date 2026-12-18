"""post_event carries decision_ms (#2682): policy evaluation time, separate from tool duration."""
import json

from conduct_cli.hooks import base


def _posted(monkeypatch, **kwargs):
    captured = []
    monkeypatch.setattr(base, "load_config", lambda: {"workspace_id": "w"})
    monkeypatch.setattr(base, "journal_append", lambda payload, url, **k: captured.append(json.loads(payload)))
    monkeypatch.setattr(base, "ensure_drain_daemon", lambda *a, **k: None)
    base.post_event("bash", {"command": "ls"}, "allowed", **kwargs)
    return captured[0]


def test_decision_ms_is_sent_when_measured(monkeypatch):
    assert _posted(monkeypatch, decision_ms=12)["decision_ms"] == 12


def test_negative_is_clamped_and_absent_when_unmeasured(monkeypatch):
    assert _posted(monkeypatch, decision_ms=-5)["decision_ms"] == 0
    assert "decision_ms" not in _posted(monkeypatch)
