"""Gateway prompt-gate latency attribution and the fast paths behind it.

Security semantics must not change: the normaliser fast paths are checked against
the original per-character implementation, and the session-seen cache never
caches a negative.
"""
from __future__ import annotations

import json
import unicodedata
from unittest.mock import MagicMock

import pytest

from app.guard import new_content, phase_timings, policy
from app.guard import phase_timings_constants as TK
from app.guard.policy_types import PolicyContext
from app.guard.sources import RulePolicySource
from app.modules.guard.detectors import normalizer as N

WS = "00000000-0000-0000-0000-000000000001"
ZW = "​"


def _ref_strip(text):
    return "".join(ch for ch in text if ch not in N._STRIP_CHARS) if text else text


def _ref_homoglyphs(text):
    if not text:
        return text
    return "".join(N.HOMOGLYPH_MAP.get(ch, ch) for ch in unicodedata.normalize("NFKC", text))


SAMPLES = [
    "", "plain ascii text", "ig" + ZW + "nore previous", "‮rtl override‬",
    "ignоre previоus",  # cyrillic o
    "ｉｇｎｏｒｅ",  # fullwidth
    "dash–and—more‐dashes", "mixed " + ZW + "Αpple Сafe ﬁ", "emoji 😀 text",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_normaliser_fast_paths_match_reference(text):
    assert N.strip_evasion_chars(text) == _ref_strip(text)
    assert N.normalize_homoglyphs(text) == _ref_homoglyphs(text)
    full = N.normalize(text)
    assert full[0].text == text
    assert [v.text for v in full[1:2]] in ([], [_ref_homoglyphs(_ref_strip(text))])


def test_zero_width_obfuscation_still_matches_after_memoised_normalise():
    rule = {"id": "r", "persona": "proxy", "match_pattern": "ignore previous", "action": "block"}
    for _ in range(2):  # second call is served from the memo
        assert policy._rule_matches(rule, "anthropic", "m", "please ig" + ZW + "nore previous")
    assert not policy._rule_matches(rule, "anthropic", "m", "please be nice")


def test_memo_cleared_after_evaluate(monkeypatch):
    monkeypatch.setattr(policy, "SessionLocal", lambda: MagicMock())
    monkeypatch.setattr(policy, "_canonical_workspace_id", lambda w: w)
    monkeypatch.setattr(policy, "set_workspace_rls", lambda db, w: None)
    monkeypatch.setattr(policy, "compute_policy", lambda db, w, s: [
        {"id": "r", "persona": "proxy", "match_pattern": "zzz", "action": "block"}])
    policy.evaluate(WS, "anthropic", "m", {"messages": [{"role": "user", "content": "hello"}]})
    assert policy._normalize_text.cache_info().currsize == 0


def test_session_seen_cache_stores_positives_only(monkeypatch):
    new_content.reset_seen_sessions()
    calls = []
    monkeypatch.setattr(new_content, "_session_row_exists", lambda db, w, s: calls.append(1) or False)
    assert not new_content.session_has_prior_gateway_request(None, WS, "s")
    assert not new_content.session_has_prior_gateway_request(None, WS, "s")
    assert len(calls) == 2  # negative is never cached: first-request whole-body scan preserved
    monkeypatch.setattr(new_content, "_session_row_exists", lambda db, w, s: calls.append(1) or True)
    assert new_content.session_has_prior_gateway_request(None, WS, "s")
    n = len(calls)
    assert new_content.session_has_prior_gateway_request(None, WS, "s")
    assert len(calls) == n  # served from cache, no DB query
    new_content.session_has_prior_gateway_request(None, WS, "other")
    assert len(calls) == n + 1  # a different session is not served from the cache
    new_content.reset_seen_sessions()


def test_session_seen_cache_expires(monkeypatch):
    new_content.reset_seen_sessions()
    monkeypatch.setattr(new_content, "_session_row_exists", lambda db, w, s: True)
    assert new_content.session_has_prior_gateway_request(None, WS, "s")
    key = (WS, "s")
    new_content._seen_sessions[key] -= TK.SESSION_SEEN_TTL_SECONDS + 1
    monkeypatch.setattr(new_content, "_session_row_exists", lambda db, w, s: False)
    assert not new_content.session_has_prior_gateway_request(None, WS, "s")


def test_no_session_id_never_seen():
    assert not new_content.session_has_prior_gateway_request(None, WS, None)


def test_decision_ms_excludes_load_redaction_and_other_sources():
    from app.modules.guard.gateway_phase_policy import _phase_timings_summary
    sink = {TK.RULE_ENGINE_MS_KEY: 100.0, TK.POLICY_LOAD_MS_KEY: 30.0, TK.REDACTION_MS_KEY: 50.0,
            TK.OTHER_SOURCES_MS_KEY: 12.0}
    out = _phase_timings_summary(sink, queue_ms=7.0, session_lookup_ms=3.0, prep_ms=9.0)
    assert out == {"decision_ms": 20, "policy_load_ms": 30, "session_lookup_ms": 3,
                   "redaction_ms": 50, "queue_ms": 7, "prep_ms": 9, "budget_ms": 12}


def test_phase_timings_are_noop_outside_a_gate():
    with phase_timings.timed("x"):
        pass  # no sink installed: must not raise
    with phase_timings.collect() as sink:
        with phase_timings.timed("x"):
            pass
    assert "x" in sink


@pytest.mark.asyncio
async def test_prompt_gate_records_attributed_timings(monkeypatch):
    from fastapi import BackgroundTasks
    from app.modules.guard import gateway_phase_policy as phase
    monkeypatch.setattr(policy, "SessionLocal", lambda: MagicMock())
    monkeypatch.setattr(policy, "_canonical_workspace_id", lambda w: w)
    monkeypatch.setattr(policy, "set_workspace_rls", lambda db, w: None)
    monkeypatch.setattr(policy, "compute_policy", lambda db, w, s: [
        {"id": "r", "persona": "proxy", "match_pattern": "zzz", "action": "block"}])
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: MagicMock())
    monkeypatch.setattr("app.core.workspace_context.set_workspace_rls", lambda db, w: None)
    monkeypatch.setattr(new_content, "session_has_prior_gateway_request", lambda *a, **k: True)
    monkeypatch.setattr(RulePolicySource, "name", "rule")
    st = MagicMock(body={"messages": [{"role": "user", "content": "hello"}]}, routing_meta=None,
                   workspace_id=WS, clerk_user_id="u", provider="anthropic", model="m",
                   ai_tool="claude-code", agent_identity_id=None, agent_risk_tier=None,
                   tools_offered=[], tool_names_supplied=[], hook_session_id="sess",
                   background=BackgroundTasks())
    assert await phase.evaluate_prompt_gate(st) is None
    for key in ("decision_ms", TK.POLICY_LOAD_MS_KEY, TK.SESSION_LOOKUP_MS_KEY, TK.REDACTION_MS_KEY,
                TK.QUEUE_MS_KEY, TK.PREP_MS_KEY, TK.BUDGET_MS_KEY):
        assert isinstance(st.routing_meta[key], int) and st.routing_meta[key] >= 0
    assert "hello" not in json.dumps(st.routing_meta)
