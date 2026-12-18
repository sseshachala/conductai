"""Offline decision-path scenarios. No network, no database, no production.

The real matchers run unchanged (``app.guard.policy.evaluate``, ``_match_policy``,
``hold_and_gate``, ``build_from_inputs``). Only the database edges are replaced
with in-memory stand-ins, so the numbers measure decision overhead and exclude
network, DB and audit-write time.
"""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable

from . import constants as C

os.environ.setdefault("DATABASE_URL", "postgresql://bench:bench@127.0.0.1:1/bench")
os.environ.setdefault("ENCRYPTION_KEY", "test-key-32-bytes-long-xxxxxxxx!")

RESPONSE_MARKER = "BENCH-RESPONSE-" + "CANARY"
# Fake credential built by concatenation: matches the seeded credential rules
# (AKIA + 16 upper-case alphanumerics) without being a real key.
FAKE_AWS_KEY = "AKIA" + "Q" * 16

BENIGN_PROMPT = (
    "Please review the following function and suggest a clearer name for the helper. "
    "The service reads configuration, validates it, and returns a typed object. "
) * 12
BENIGN_REPLY = (
    "Here is a refactor that keeps behaviour identical while naming the helper "
    "load_validated_config. The function now returns early on invalid input. "
) * 20


def load_packs() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(C.PACK_DIR.glob("*.json"))]


def pack_versions(packs: list[dict]) -> dict[str, str]:
    return {p["slug"]: p["version"] for p in packs}


def _inputs(packs: list[dict]) -> dict:
    rules = []
    for pack in packs:
        rules.extend({**r, "source_pack": pack["slug"]} for r in pack["rules"])
    # Seeded packs carry no response-gate blocking rule, so add one custom rule,
    # the same shape as a customer-authored response rule (gates: ["response"]).
    custom = [{
        "rule_id": "bench-response-canary", "persona": None,
        "body": {
            "id": "bench-response-canary", "match_pattern": RESPONSE_MARKER,
            "action": "block", "severity": "high", "gates": ["response"],
            "message": "Benchmark response canary.",
        },
    }]
    return {"pack_rules": rules, "custom_rules": custom, "overrides": []}


def build_rules(packs: list[dict], persona: str) -> list[dict]:
    from app.modules.guard.policy_engine import build_from_inputs
    return build_from_inputs(_inputs(packs), persona, datetime.now(timezone.utc))


class _FakeSession:
    def close(self) -> None:
        return None


@contextmanager
def offline_policy_engine(proxy_rules: list[dict]):
    """Swap policy.evaluate's DB edges for in-memory stand-ins."""
    import app.guard.policy as policy

    names = ("SessionLocal", "set_workspace_rls", "compute_policy",
             "_canonical_workspace_id", "_workspace_advisory_mode")
    saved = {n: getattr(policy, n) for n in names}
    policy.SessionLocal = _FakeSession
    policy.set_workspace_rls = lambda db, ws: None
    policy.compute_policy = lambda db, ws, persona: proxy_rules
    policy._canonical_workspace_id = lambda ws: C.WORKSPACE_ID
    policy._workspace_advisory_mode = lambda db, ws: False
    try:
        yield policy
    finally:
        for n, v in saved.items():
            setattr(policy, n, v)


def _sse_stream(text: str, chunks: int) -> list[bytes]:
    """An Anthropic-style SSE reply split into about ``chunks`` text deltas."""
    size = max(1, len(text) // chunks)
    frames = [b'event: message_start\ndata: {"type":"message_start"}\n\n']
    for i in range(0, len(text), size):
        delta = json.dumps({"type": "content_block_delta", "index": 0,
                            "delta": {"type": "text_delta", "text": text[i:i + size]}})
        frames.append(f"event: content_block_delta\ndata: {delta}\n\n".encode())
    frames.append(b'event: message_stop\ndata: {"type":"message_stop"}\n\n')
    return frames


async def _replay(frames: list[bytes]):
    for frame in frames:
        yield frame


def build_scenarios(packs: list[dict]):
    """Return (scenarios, validators, meta). Must run inside offline_policy_engine.

    Validators prove each scenario takes the decision it is named for, so the
    benchmark cannot silently time a no-op path.
    """
    from app.guard.policy_types import PolicyContext
    from app.guard.sources import RulePolicySource
    from app.modules.guard.gateway_helpers import _extract_stream_text
    from app.modules.guard.gateway_stream_hold import hold_and_gate, withheld_verdict
    from app.modules.guard.routers.mcp_helpers import _match_policy
    from app.modules.guard.policy_engine import build_from_inputs

    agent_rules = build_rules(packs, "agent")
    proxy_rules = build_rules(packs, "proxy")
    inputs_all = _inputs(packs)
    source = RulePolicySource()
    loop = asyncio.new_event_loop()

    def make_ctx(body: dict, gate: str):
        return PolicyContext(
            workspace_id=C.WORKSPACE_ID, clerk_user_id=None, agent_identity_id=None,
            provider="anthropic", model="claude-sonnet-5-5", body=body, input_tokens=0,
            db=None, gate=gate, risk_tier=None, ai_tool="claude-code",
        )

    benign_frames = _sse_stream(BENIGN_REPLY, C.STREAM_CHUNKS)
    # The marker sits in its own delta. _extract_stream_text joins deltas with
    # newlines, so a marker split across deltas would not match (reported in
    # the PR as a finding, not benchmarked).
    blocked_frames = benign_frames[:-1] + _sse_stream(RESPONSE_MARKER, 1)[1:]

    async def _check(body: bytes):
        text = _extract_stream_text(body)
        if not text:
            return None
        decision = source.evaluate(make_ctx({"content": [{"type": "text", "text": text}]}, "response"))
        return withheld_verdict(decision)

    async def _drain(frames: list[bytes]) -> bytes:
        out = bytearray()
        async for chunk in hold_and_gate(_replay(frames), operation="anthropic_messages", check=_check):
            out.extend(chunk)
        return bytes(out)

    def prompt(text):
        body = {"messages": [{"role": "user", "content": text}]}
        return lambda: source.evaluate(make_ctx(body, "prompt"))

    def prompt_redacted(text):
        body = {"messages": [{"role": "user", "content": text}]}

        def _run():
            ctx = make_ctx(body, "prompt")
            return source.evaluate(ctx), ctx
        return _run

    def response(text):
        body = {"content": [{"type": "text", "text": text}]}
        return lambda: source.evaluate(make_ctx(body, "response"))

    def hook(tool, tool_input, pep=None):
        return lambda: _match_policy(tool, tool_input, agent_rules, gate="action", pep=pep, ai_tool="claude-code")

    def compile_all():
        now = datetime.now(timezone.utc)
        return len(build_from_inputs(inputs_all, "agent", now)) + len(build_from_inputs(inputs_all, "proxy", now))

    benign_cmd = {"file_path": "/work/app/service.py", "offset": 0, "limit": 200}
    blocked_cmd = {"file_path": "/work/app/service.py", "content": "AWS_KEY = '" + FAKE_AWS_KEY + "'\n"}

    scenarios: dict[str, Callable[[], object]] = {
        "hook_action_benign": hook("Read", benign_cmd),
        "hook_action_blocked": hook("Write", blocked_cmd),
        "mcp_guard_check_benign": hook("Read", benign_cmd, pep="mcp"),
        "mcp_guard_check_blocked": hook("Write", blocked_cmd, pep="mcp"),
        "gateway_prompt_benign": prompt(BENIGN_PROMPT),
        "gateway_prompt_blocked": prompt_redacted(BENIGN_PROMPT + " key=" + FAKE_AWS_KEY),
        "gateway_response_benign": response(BENIGN_REPLY),
        "gateway_response_blocked": response(BENIGN_REPLY + RESPONSE_MARKER),
        "stream_hold_benign": lambda: loop.run_until_complete(_drain(benign_frames)),
        "stream_hold_blocked": lambda: loop.run_until_complete(_drain(blocked_frames)),
        "policy_compile_all_packs": compile_all,
    }
    not_block = lambda r: r is None or r.get("action") != "block"  # noqa: E731
    is_block = lambda r: bool(r) and r.get("action") == "block"  # noqa: E731
    d_allow = lambda r: r.action.value != "BLOCK"  # noqa: E731
    d_block = lambda r: r.action.value == "BLOCK"  # noqa: E731
    marker = RESPONSE_MARKER.encode()
    validators: dict[str, Callable[[object], bool]] = {
        "hook_action_benign": not_block,
        "hook_action_blocked": is_block,
        "mcp_guard_check_benign": not_block,
        "mcp_guard_check_blocked": is_block,
        "gateway_prompt_benign": d_allow,
        # conduct-base 2.21.0: the credential rule redacts and forwards instead of blocking.
        "gateway_prompt_blocked": lambda r: r[0].action.value != "BLOCK" and "redaction" in r[1].extras,
        "gateway_response_benign": d_allow,
        "gateway_response_blocked": d_block,
        "stream_hold_benign": lambda b: b"message_stop" in b and marker not in b,
        "stream_hold_blocked": lambda b: b"event: error" in b and marker not in b,
        "policy_compile_all_packs": lambda n: n > 100,
    }
    meta = {
        "agent_rules": len(agent_rules), "proxy_rules": len(proxy_rules),
        "stream_frames": len(benign_frames), "stream_bytes": sum(map(len, benign_frames)),
        "prompt_chars": len(BENIGN_PROMPT), "reply_chars": len(BENIGN_REPLY),
    }
    return scenarios, validators, meta
