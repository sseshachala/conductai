"""Dedupe / state-change logic, redaction, Slack and the end-to-end runner."""
from __future__ import annotations

import json

import alerting
import github_findings as gf
import probes
import run
import state as st
from constants import FAIL, PASS, REDACTED, UNAVAILABLE
from probes import CheckResult
from redact import redact

OK = CheckResult("a", PASS, "200")
BAD = CheckResult("a", FAIL, "got 200, expected 404")


def test_first_run_failure_is_new_and_pass_is_silent():
    assert st.diff(st.empty_state(), [OK], {}).any is False
    ch = st.diff(st.empty_state(), [BAD], {})
    assert [r.name for r in ch.new_failures] == ["a"]


def test_persisting_failure_is_deduped_then_recovery_alerts():
    prev = st.build_state([BAD], {})
    assert st.diff(prev, [BAD], {}).any is False
    ch = st.diff(prev, [OK], {})
    assert [r.name for r in ch.recoveries] == ["a"] and not ch.new_failures


def test_findings_new_and_resolved():
    prev = st.build_state([OK], {"dependabot:1": "critical x"})
    ch = st.diff(prev, [OK], {"dependabot:2": "high y"})
    assert ch.new_findings == {"dependabot:2": "high y"}
    assert ch.resolved_findings == {"dependabot:1": "critical x"}
    assert st.diff(prev, [OK], {"dependabot:1": "critical x"}).any is False


def test_unavailable_source_carries_findings_forward():
    prev = st.build_state([OK], {"secret_scanning:4": "PAT", "dependabot:1": "c"})
    merged = st.merge_findings(prev, {"dependabot:1": "c"}, {"secret_scanning"})
    assert st.diff(prev, [OK], merged).any is False


def test_unavailable_check_keeps_previous_word():
    prev = st.build_state([BAD], {})
    carried = st.carry_unavailable(prev, [CheckResult("a", UNAVAILABLE, "x")])
    assert carried[0].status == FAIL
    assert st.diff(prev, carried, {}).any is False


def test_state_roundtrip_and_corrupt_file(tmp_path):
    path = tmp_path / "s" / "state.json"
    st.save(path, st.build_state([BAD], {"k:1": "v"}))
    assert st.load(path)["checks"] == {"a": FAIL}
    path.write_text("{not json")
    assert st.load(path) == st.empty_state()
    path.write_text(json.dumps({"version": 999}))
    assert st.load(path) == st.empty_state()


# --- redaction ----------------------------------------------------------------

def test_redacts_known_secret_shapes():
    hook = "https://hooks.slack.com/services/" + "T000/B000/" + "x" * 24
    pat = "ghp_" + "a" * 36
    xoxb = "xoxb-" + "1234567890-abcdef"
    text = f"url={hook} auth=Bearer {'z' * 30} tok={pat} slack={xoxb} " \
           f"https://user:pw@host/x?token=abc123&ok=1 key sk-{'q' * 20}"
    out = redact(text)
    for leaked in (hook, pat, xoxb, "z" * 30, "user:pw", "abc123", "q" * 20):
        assert leaked not in out
    assert "ok=1" in out and REDACTED in out


def test_redacts_explicit_secrets_and_truncates():
    secret = "opaque-value-" + "9" * 8
    assert secret not in redact(f"x {secret} y", (secret,))
    assert len(redact("A" * 10000)) < 4000


def test_slack_message_is_redacted_and_post_never_echoes_url():
    hook = "https://hooks.slack.com/services/" + "T1/B1/" + "y" * 24
    ch = st.Changes(new_failures=[CheckResult("x", FAIL, f"leak {hook}")],
                    new_findings={"secret_scanning:1": "GitHub PAT"})
    msg = alerting.format_message(ch, "https://github.com/o/r/actions/runs/1")
    assert hook not in msg and "NEW FAILURE x" in msg and "NEW FINDING" in msg

    def boom(url, payload):
        raise OSError(url)

    ok, note = alerting.post_slack(hook, msg, post=boom)
    assert not ok and hook not in note
    ok, note = alerting.post_slack("", msg)
    assert not ok and "not set" in note
    sent = []
    ok, _ = alerting.post_slack(hook, msg, post=lambda u, p: sent.append(p) or 200)
    assert ok and json.loads(sent[0])["text"] == msg


def test_summary_table_lists_every_check():
    rows = [OK, CheckResult("b|c", FAIL, "d"), CheckResult("s", UNAVAILABLE, "HTTP 403", "github")]
    md = alerting.summary_markdown(rows, st.Changes(), 3, {}, ["n"])
    assert "| probe | a | PASS |" in md and "b\\|c" in md and "UNAVAILABLE" in md
    assert "counted 4xx" in md and "none (no alert sent)" in md


# --- end-to-end runner (all I/O mocked) ---------------------------------------

def _patch(monkeypatch, probe_status=PASS, findings=None):
    def fake_probes(bases):
        return [CheckResult("api health", probe_status, "x")], 0

    def fake_fetch(**_kw):
        f = findings or {}
        return [gf.FindingSet(CheckResult(t, FAIL if f else PASS, "", "github"),
                              f if s == "dependabot" else {}) for s, t, _p in gf.SOURCES]

    monkeypatch.setattr(probes, "run_probes", fake_probes)
    monkeypatch.setattr(gf, "fetch_all", fake_fetch)
    posted = []
    monkeypatch.setattr(alerting, "post_slack",
                        lambda url, text: (posted.append(text) or (bool(url), "n")))
    return posted


def _env(tmp_path, slack=""):
    return {"SECMON_STATE_FILE": str(tmp_path / "state.json"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
            "SECURITY_SLACK_WEBHOOK_URL": slack, "GITHUB_TOKEN": "t" * 12}


def test_runner_alerts_once_then_dedupes_then_recovers(monkeypatch, tmp_path, capsys):
    hook = "https://hooks.slack.com/services/" + "T/B/" + "k" * 24
    posted = _patch(monkeypatch, FAIL)
    assert run.main(_env(tmp_path, hook)) == 1 and len(posted) == 1
    assert run.main(_env(tmp_path, hook)) == 0 and len(posted) == 1  # deduped, no repeat email
    _patch(monkeypatch, PASS)
    assert run.main(_env(tmp_path, hook)) == 0
    out = capsys.readouterr().out
    assert hook not in out and "t" * 12 not in out
    assert "| probe | api health |" in (tmp_path / "summary.md").read_text()


def test_runner_without_slack_still_fails_on_failure(monkeypatch, tmp_path):
    _patch(monkeypatch, FAIL)
    assert run.main(_env(tmp_path)) == 1
    assert run.main(_env(tmp_path)) == 0  # persisting failure reported once


def test_runner_new_finding_fails_once(monkeypatch, tmp_path):
    _patch(monkeypatch, PASS, {"dependabot:5": "critical pkg"})
    assert run.main(_env(tmp_path)) == 1
    assert run.main(_env(tmp_path)) == 0  # still open, already reported


def test_runner_keeps_state_when_slack_delivery_fails(monkeypatch, tmp_path):
    _patch(monkeypatch, FAIL)
    monkeypatch.setattr(alerting, "post_slack", lambda url, text: (False, "HTTP 500"))
    env = _env(tmp_path, "https://hooks.slack.com/services/" + "T/B/" + "m" * 24)
    assert run.main(env) == 1
    assert not (tmp_path / "state.json").exists()
