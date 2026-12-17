"""Response classification and usage parsing for scripts/stress_gateway.py.

Pure functions (no I/O) split out of the main script to keep it under the
1,000-line source limit. ``stress_gateway`` re-exports every name here.
"""
from __future__ import annotations

import json

# Buckets marked ``rejected=True`` were refused before upstream
# inference dispatch (best-effort, client-visible only). The reviewer's
# point on P2 #3: do not attribute an unclassified 429/503 to the
# upstream provider — Conduct also emits both codes for local rate
# limits, missing credentials, and audit failures. Default to
# ``unknown_origin`` when the body prefix does not name a layer.
_KNOWN_CONDUCT_ERROR_MARKERS = (
    ("conduct_gateway_admission_refused",            "conduct_admission_refused",       True),
    ("budget_reservation_refused",                   "conduct_budget_refused",          True),
    ("conduct_guard_proxy",                          "conduct_guard_proxy",             True),
    ("policy_block",                                 "conduct_policy_block",            True),
    ("rate-limit",                                   "conduct_rate_limit",              True),
    ("trial_exceeded",                               "conduct_trial_quota",             True),
    # #2159 PR 2 — tool_call arguments failed validation (JSON parse or
    # non-string type). Terminal, upstream was already billed. Rejected=False
    # because the upstream call DID happen — this is a post-dispatch decision
    # to refuse the response, not backpressure.
    ("conduct_gateway_tool_arguments_validation_failed", "conduct_tool_args_validation_failed", False),
)


def _sse_scan_tool_signals(body: bytes) -> tuple[bool, bool, bool]:
    """Scan a streamed SSE response for tool_call + correlation + error signals.

    Returns ``(saw_tool_call, saw_correlation_frame, saw_error_frame)``.

    - ``saw_tool_call``: at least one ``choices[].delta.tool_calls`` or a
      synthesized ``choices[].delta.tool_calls`` from the wrapper.
    - ``saw_correlation_frame``: the in-band
      ``{"conduct": {"tool_call_correlation_ids": ...}}`` envelope from
      #2158.
    - ``saw_error_frame``: a terminal
      ``{"error": {"type": "conduct_gateway_tool_arguments_validation_failed",
      ...}}`` from the stream-gate. Callers must count these as admitted
      failures — otherwise a run where every tool_call gets refused by
      the response gate reports as 100% "success" (green load, red
      users). #2173 fix.

    Accepts ``data:`` with or without a following space per SSE spec.
    Earlier code required the space, which meant a valid provider frame
    of the form ``data:{...}`` would bypass the scanner silently.
    """
    saw_tc = False
    saw_corr = False
    saw_err = False
    for line in body.split(b"\n"):
        line = line.strip()
        if not line.startswith(b"data:"):
            continue
        # Accept both ``data:`` and ``data: `` payloads.
        payload = line[len(b"data:"):].lstrip(b" ")
        if payload == b"[DONE]":
            continue
        try:
            _obj = json.loads(payload.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(_obj, dict):
            continue
        if "error" in _obj and isinstance(_obj["error"], dict):
            saw_err = True
        if "conduct" in _obj and isinstance(_obj["conduct"], dict):
            if _obj["conduct"].get("tool_call_correlation_ids"):
                saw_corr = True
        for choice in _obj.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") or {}
            if isinstance(delta, dict) and delta.get("tool_calls"):
                saw_tc = True
        if saw_tc and saw_corr and saw_err:
            break
    return saw_tc, saw_corr, saw_err


def _classify_error(status: int, body: bytes) -> tuple[str, bool]:
    """Return ``(category, rejected_before_dispatch)``.

    A bucket flagged ``rejected=True`` did not reach upstream inference
    (best-effort, client-visible only). This distinction matters because
    the admitted-request error rate is the real production-readiness
    signal; rejections are a separate axis (backpressure / policy).

    Unclassified 429/503 map to ``unknown_origin`` — reviewer P2 #3.
    Conduct emits 429 for admission, local rate-limit rules, and trial
    quota; 503 for budget refusal, missing credentials, and audit
    failures. Do not guess the origin from status alone.
    """
    if 200 <= status < 300:
        return "ok", False
    if status == 597:
        return "stream_truncated", False  # 200 arrived, body errored mid-drain
    if status == 599:
        return "client_timeout", False  # client aborted; upstream may have been called
    if status == 598:
        return "client_error", False    # transport failure client-side; unknown
    snippet = body[:512].decode("utf-8", "replace") if body else ""
    for marker, bucket, is_rejection in _KNOWN_CONDUCT_ERROR_MARKERS:
        if marker in snippet:
            return bucket, is_rejection
    # Guard's policy-block response uses HTTP 451.
    if status == 451:
        return "conduct_policy_block", True
    if status in (401, 403):
        return "conduct_auth", True
    if status in (429, 503):
        return "unknown_origin", False  # could be Conduct OR upstream — do not guess
    if 500 <= status < 600:
        return "upstream_5xx", False
    if 400 <= status < 500:
        return "client_4xx", False
    return "other", False


def _parse_usage_payload(resp: bytes, *, stream: bool) -> dict:
    """Pull the usage dict out of a completions response.

    Non-streaming: response is one JSON object; parse the whole body.
    Streaming: response is SSE (``data: {...}\\n\\n`` frames + final
    ``data: [DONE]\\n\\n``). Return the LAST parseable frame that
    contains a ``usage`` key — that's the accounting frame OpenAI emits
    when ``stream_options.include_usage=true`` is set.
    """
    if not stream:
        return json.loads(resp)
    last_with_usage: dict = {}
    for raw_line in resp.split(b"\n"):
        line = raw_line.strip()
        if not line.startswith(b"data: "):
            continue
        payload = line[len(b"data: "):]
        if payload == b"[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("usage"):
            last_with_usage = obj
    return last_with_usage
