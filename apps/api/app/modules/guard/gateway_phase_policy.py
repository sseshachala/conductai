"""Gateway lifecycle phase 3: prompt gate → rate limit (#2399).

Extracted verbatim from ``handle_gateway_request``: composed-engine
policy evaluation on the prompt (block / approval short-circuit), the
audit decision mapping, and the rate-limit check (v2 profile quotas or
the legacy workspace/agent limits). ``record_failure`` is the old
``_record_failure`` closure; it reads ``routing_meta`` at call time, as
the closure did.
"""
from __future__ import annotations

import time

import structlog
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.guard import phase_timings as _phase_timings
from app.guard import phase_timings_constants as _TK
from app.modules.guard.adoption_metrics_constants import DECISION_MS_KEY
from app.modules.guard.gateway_request_state import GatewayCall

log = structlog.get_logger(__name__)


async def evaluate_prompt_gate(st: GatewayCall) -> JSONResponse | None:
    """Step 4c — pre-call Guard policy evaluation (composed engine, #1225 Phase 4)."""
    from app.guard.audit import record as _record_audit
    from app.guard.policy import flatten_prompt as _flatten_prompt
    from app.guard.router import fail_closed as _fail_closed
    from app.runtime.accounting.estimator import estimate_tokens as _estimate_tokens

    request, background, body = st.request, st.background, st.body
    workspace_id, clerk_user_id = st.workspace_id, st.clerk_user_id
    provider, model, ai_tool = st.provider, st.model, st.ai_tool
    _agent_identity_id = st.agent_identity_id
    # P1 review fix — offloaded to threadpool with an owned session
    # (was sync DB-heavy eval on the event loop).
    prompt_summary = st.prompt_summary = _flatten_prompt(body)[:200]

    _submitted = time.perf_counter()

    def _eval_prompt_policy_owned():
        _thread_started = time.perf_counter()
        with _phase_timings.collect() as _sink:
            _result = _eval_prompt_policy_timed(_thread_started - _submitted, _sink)
        return _result

    def _eval_prompt_policy_timed(_queue_s, _sink):
        from app.core.database import SessionLocal as _SL
        from app.core.workspace_context import set_workspace_rls
        from app.guard.policy import evaluate_composed as _eval_composed
        from app.guard.new_content import new_content_body, session_has_prior_gateway_request
        from app.guard.policy_types import PolicyContext as _PolicyContext
        _prep_started = time.perf_counter()
        _db_local = _SL()
        try:
            set_workspace_rls(_db_local, workspace_id)
            # Block/approval rules scan only content new in this request, except on the
            # first gateway request of a session, which is scanned whole once.
            _new_body = None
            _lookup_started = time.perf_counter()
            try:
                if session_has_prior_gateway_request(_db_local, workspace_id, st.hook_session_id):
                    _new_body = new_content_body(body)
            except Exception as exc:  # noqa: BLE001 - unknown history = scan everything
                log.warning("guard.proxy.session_history_lookup_failed", error_type=type(exc).__name__)
            _lookup_ms = (time.perf_counter() - _lookup_started) * 1000.0
            _ctx = _PolicyContext(
                workspace_id=workspace_id,
                clerk_user_id=clerk_user_id,
                agent_identity_id=str(_agent_identity_id) if _agent_identity_id else None,
                provider=provider,
                model=model,
                body=body,
                input_tokens=_estimate_tokens(body).input_tokens,
                db=_db_local,
                new_content_body=_new_body,
                gate="prompt",
                risk_tier=st.agent_risk_tier,
                ai_tool=ai_tool or None,
                # #2159 PR 2 (#2156) — tool-name signals populated on
                # the request-gate side. Empty list stays semantically
                # distinct from None (unset) so rules can distinguish.
                tool_names_offered=st.tools_offered or None,
                tool_names_supplied=st.tool_names_supplied or None,
            )
            _eval_started = time.perf_counter()
            _prep_ms = (_eval_started - _prep_started) * 1000.0 - _lookup_ms
            _decision = _eval_composed(_ctx)
            _timings = _phase_timings_summary(
                _sink, queue_ms=_queue_s * 1000.0, session_lookup_ms=_lookup_ms, prep_ms=_prep_ms)
            return _decision, _ctx.extras.get("redaction"), _new_body is not None, _timings
        finally:
            _db_local.close()

    _pd, _redaction, _new_only, _phase_ms = await run_in_threadpool(_eval_prompt_policy_owned)
    # Same new-content decision for the per-target check (no second session lookup).
    st.new_content_body = _new_content_for(body) if _new_only else None
    # #2682 — decision_ms is policy evaluation only (rule matching), read by adoption metrics.
    # Policy load, session lookup, redaction, threadpool queueing, budget reads and request
    # prep are recorded separately so the overhead is attributable.
    st.routing_meta = {**(st.routing_meta or {}), **_phase_ms}
    decision = st.decision = _pd.extras.get("raw") or {
        "action": _pd.action.value,
        "rule_id": _pd.rule_id,
        "message": _pd.reason,
        "matched_rules": _pd.matched_rules,
        "defense_score": _pd.defense_score,
        "inject_guidance": _pd.inject_guidance,
        "guidance": _pd.guidance,
        "rule": _pd.extras.get("rule"),
    }
    _action = _pd.action.value
    st.guidance_text = _pd.guidance if _pd.inject_guidance else None

    # #2384 — record which content source carried the match (user text,
    # tool_result, tool_description) in routing_meta (JSONB) so the audit row
    # shows where an indirect injection came from. Set before render_block /
    # render_approval, which persist st.routing_meta.
    _content_source = decision.get("content_source") if isinstance(decision, dict) else None
    if _content_source and _action != "ALLOW":
        st.routing_meta = {**(st.routing_meta or {}), "content_source": _content_source}

    if _pd.blocks:
        from app.modules.guard.routers._proxy_helpers import render_block as _render_block
        return _render_block(
            _pd, background, workspace_id, clerk_user_id, ai_tool, provider,
            model, body, prompt_summary, st.user_email, st.run_id, st.workflow,
            st.workflow_id, st.hook_session_id, st.started, _record_audit, _fail_closed,
            is_trial=st.is_trial,
            routing_meta=st.routing_meta, agent_identity_id=_agent_identity_id,
            route=request.url.path,
        )

    if _pd.needs_approval:
        from app.modules.guard.routers._proxy_helpers import render_approval as _render_approval
        _approval_response = _render_approval(
            _pd, background, workspace_id, clerk_user_id, ai_tool, provider,
            model, body, prompt_summary, st.user_email, st.run_id, st.workflow,
            st.workflow_id, st.hook_session_id, st.started, _record_audit,
            routing_meta=st.routing_meta, agent_identity_id=_agent_identity_id,
            route=request.url.path, token=st.token,
        )
        if _approval_response is not None:
            return _approval_response
        # #2687: a bound approval for this exact request was consumed once.
        st.audit_decision, st.audit_rule_id = "allowed", _pd.rule_id
        return None

    # Map internal action to audit decision string
    st.audit_decision = "warned" if _action == "WARN" else "allowed"
    st.audit_rule_id = decision["rule_id"] if _action == "WARN" else None
    if _redaction is not None:
        _apply_redaction(st, _redaction, warned=_action == "WARN")
    return None


def _phase_timings_summary(sink: dict, *, queue_ms: float, session_lookup_ms: float, prep_ms: float) -> dict:
    """routing_meta timing keys (whole ms). decision_ms excludes load, redaction and other sources."""
    rule_engine = sink.get(_TK.RULE_ENGINE_MS_KEY, 0.0)
    load = sink.get(_TK.POLICY_LOAD_MS_KEY, 0.0)
    redaction = sink.get(_TK.REDACTION_MS_KEY, 0.0)
    return {
        DECISION_MS_KEY: int(max(rule_engine - load - redaction, 0.0)),
        _TK.POLICY_LOAD_MS_KEY: int(load),
        _TK.SESSION_LOOKUP_MS_KEY: int(session_lookup_ms),
        _TK.REDACTION_MS_KEY: int(redaction),
        _TK.QUEUE_MS_KEY: int(queue_ms),
        _TK.PREP_MS_KEY: int(max(prep_ms, 0.0)),
        _TK.BUDGET_MS_KEY: int(sink.get(_TK.OTHER_SOURCES_MS_KEY, 0.0)),
    }


def _new_content_for(body):
    from app.guard.new_content import new_content_body

    return new_content_body(body)


def _apply_redaction(st: GatewayCall, redaction, *, warned: bool) -> None:
    """Forward the redacted body; audit rule ids and counts per kind, never the text."""
    from app.guard import redaction_constants as RC
    from app.guard.policy import flatten_prompt as _flatten_prompt

    st.body = redaction.body
    if st.new_content_body is not None:  # per-target check sees the redacted new content
        st.new_content_body = _new_content_for(st.body)
    st.prompt_summary = _flatten_prompt(st.body)[:200]  # summary must not carry the secret
    st.routing_meta = {**(st.routing_meta or {}), RC.ROUTING_META_KEY: redaction.counts}
    if not warned:
        st.audit_decision = RC.AUDIT_DECISION_REDACTED
        st.audit_rule_id = redaction.rule_ids[0]
    log.info("guard.proxy.credential_redacted", workspace_id=st.workspace_id,
             rule_ids=redaction.rule_ids, counts=redaction.counts, total=redaction.total)


def record_failure(st: GatewayCall, status: int, message: str, *, rule_id: str | None = None) -> None:
    """Queue the single-phase audit row for a pre-dispatch refusal."""
    from app.guard.audit import record as _record_audit

    st.background.add_task(
        _record_audit,
        st.workspace_id, st.clerk_user_id, st.ai_tool, st.provider, st.model,
        "blocked" if status in (403, 429) else st.audit_decision,
        rule_id or st.audit_rule_id,
        int((time.monotonic() - st.started) * 1000),
        body=st.body, response_bytes=None, prompt_summary=st.prompt_summary,
        user_email=st.user_email, conductai_run_id=st.run_id,
        conductai_workflow=st.workflow, conductai_workflow_id=st.workflow_id,
        hook_session_id=st.hook_session_id, routing_meta=st.routing_meta,
        execution_status="error", result_summary=f"HTTP {status}: {message}"[:500],
        agent_identity_id=st.agent_identity_str,
        route=st.request.url.path,
    )


def rate_limit_fail_closed(canonical_profile: bool) -> bool:
    """Canonical profiles fail closed on a rate-limit store outage outside local."""
    return bool(canonical_profile) and not settings.is_local_environment


async def check_rate_limits(st: GatewayCall) -> JSONResponse | None:
    """v2 checks shared profile and agent-wide quotas atomically.
    Legacy traffic keeps its original workspace/agent limits."""
    from app.guard.router import fail_closed as _fail_closed
    from app.modules.guard.rate_limit import check_rate_limit as _check_rate_limit
    from app.runtime.accounting.estimator import estimate_tokens as _estimate_tokens

    workspace_id, body, _v2_plan = st.workspace_id, st.body, st.v2_plan
    _agent_identity_id = st.agent_identity_id

    def _rate_check_owned():
        from app.core.database import SessionLocal as _SL
        from app.core.workspace_context import set_workspace_rls
        _db_local = _SL()
        try:
            if _v2_plan is not None:
                from app.modules.guard.gateway_profile_rate_limit import check_profile_rate_limit, reserved_profile_tokens
                return check_profile_rate_limit(
                    _db_local, workspace_id=workspace_id,
                    profile_id=getattr(_v2_plan.resolved, "profile_id", None),
                    revision_id=_v2_plan.resolved.revision_id,
                    agent_identity_id=str(_agent_identity_id) if _agent_identity_id else None,
                    reserved_tokens=reserved_profile_tokens(body, _v2_plan.operation),
                )
            set_workspace_rls(_db_local, workspace_id)
            return _check_rate_limit(
                _db_local,
                workspace_id=workspace_id,
                agent_identity_id=str(_agent_identity_id) if _agent_identity_id else None,
                input_tokens=_estimate_tokens(body).input_tokens,
                fail_closed=rate_limit_fail_closed(st.canonical_profile),
            )
        finally:
            _db_local.close()
    _rate = await run_in_threadpool(_rate_check_owned)
    st.profile_rate_admission = getattr(_rate, "admission", None)
    if _rate.limited:
        log.info(
            "guard.proxy.rate_limited",
            workspace_id=workspace_id,
            scope=_rate.scope,
            metric=_rate.metric,
            limit=_rate.limit,
            current=_rate.current,
        )
        status = getattr(_rate, "status", 429)
        record_failure(st, status, _rate.reason, rule_id="rate-limit")
        retry_after = getattr(_rate, "retry_after", 60)
        from app.modules.guard import gateway_error_constants as _EC
        from app.modules.guard.gateway_error_shapes import client_operation, provider_error_response
        response = provider_error_response(
            client_operation(st), status,
            _EC.KIND_RATE_LIMIT if status == 429 else _EC.KIND_UNAVAILABLE,
            _rate.reason, rule_id="rate-limit", retry_after=retry_after,
            openai_type={"rpm": "requests", "tpm": "tokens"}.get(_rate.metric),
        ) or _fail_closed(status, _rate.reason)
        response.headers["Retry-After"] = str(retry_after)
        return response
    return None
