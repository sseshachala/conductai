"""Guard audit sink — records every proxy/gateway decision to
``guard_audit_events``.

Single source of truth for "what decision was made and by whom." Numbers
(``tokens_before``, ``tokens_after``, ``cost_usd_after``) come from the
shared accounting engine (``app.runtime.accounting``) — no local math.

Public API:
- record(...)              — background-safe DB write of one audit event
- insert_accepted(...)     — durable pre-inference audit row (Phase 1)
- finalize(...)            — flip accepted → finalized after inference
- renew_lease(...)         — stream heartbeat

#2209 Tier 1 (post-cutover): removed the legacy compat shims
(``_estimate_input_tokens``, ``_extract_token_counts``, ``_compute_cost``,
``_compute_audit_cost``). The audit numbers now match the receipts on
``llm_attempt_receipts`` exactly — cache_read + cache_write tokens are
included where they were silently dropped before. Spend UIs, ledger
enforcement, and the Redis rebuild counter now all agree.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import structlog
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.workspace_context import set_workspace_rls
from app.modules.guard.audit_redaction import scrub_json, scrub_text

log = structlog.get_logger(__name__)


# ─── Shared accounting helpers ────────────────────────────────────────────────
#
# One-stop token extraction + pricing for the audit path. Same normalizer +
# PricingService the receipts use, so audit and receipts can never disagree.


def _family_for(provider: str, operation: str | None = None):
    """Pick the normalizer family for an audit call."""
    from app.runtime.accounting.normalizers import ProviderFamily

    if operation and "responses" in operation.lower():
        return ProviderFamily.OPENAI_RESPONSES
    return {
        "anthropic": ProviderFamily.ANTHROPIC_MESSAGES,
        "openai": ProviderFamily.OPENAI_CHAT,
        "perplexity": ProviderFamily.OPENAI_CHAT,
        "litellm": ProviderFamily.LITELLM,
    }.get((provider or "").lower(), ProviderFamily.OPENAI_CHAT)


def _looks_like_sse(response_bytes: bytes) -> bool:
    if not response_bytes:
        return False
    head = response_bytes[:64].lstrip()
    return head.startswith((b"event:", b"data:", b":"))


@dataclass(frozen=True)
class AuditUsage:
    """Tokens + cost for one audit row, with provenance (#2069).

    ``None`` always means "not known"; it is never coerced to 0. ``source``
    / ``status`` map to ``guard_audit_events.usage_source`` / ``usage_status``.
    """

    input_tokens: Optional[int]
    output_tokens: Optional[int]
    cost_usd: Optional[float]
    source: Optional[str]
    status: str


_USAGE_SOURCE = {
    "provider_reported": "provider_reported",
    "normalized_stream": "provider_reported",
    "reconciled": "provider_reported",
    "estimated": "estimated",
    "missing": "unavailable",
}


def _estimated_input(body: dict | None) -> Optional[int]:
    return _estimate_input_tokens_bounded(body) if body else None


def _audit_usage(
    *,
    provider: str,
    model: str,
    body: dict,
    response_bytes: bytes | None,
    routing_meta: dict | None,
    execution_status: str | None,
    operation: str | None = None,
    decision: str | None = None,
) -> AuditUsage:
    """Usage for one audit row.

    - Response bytes present: normalize + price through the accounting
      engine. Provider zeros stay zeros; absent fields stay ``None``.
      ``status`` is the normalizer's completeness (complete / partial /
      unavailable), so an interrupted stream keeps the counts it saw and
      is labelled partial.
    - No response bytes, blocked before any upstream attempt (no attempt
      records in ``routing_meta``): input is a prompt *estimate*, output
      is a known 0 because nothing was consumed upstream
      (``status='no_upstream'``).
    - No response bytes otherwise (upstream error, response lost):
      upstream consumption is unknown. Input keeps the prompt estimate
      (source ``estimated``); output is ``None``; ``status='unavailable'``.

    ``routing_meta.billable == False`` => cost is None. Pricing uses
    ``strict=False``: an unknown model leaves cost None but the row lands.
    """
    from app.runtime.accounting.normalizers import normalize_json, normalize_sse
    from app.runtime.accounting.pricing import default_pricing_service

    meta = routing_meta if isinstance(routing_meta, dict) else {}
    billable = meta.get("billable") is not False

    if response_bytes:
        try:
            # Durable finalization has no route argument; Gateway carries
            # the operation in routing metadata for both audit writers.
            operation = meta.get("operation") or meta.get("v2_operation") or operation
            family = _family_for(provider, operation)
            if _looks_like_sse(response_bytes):
                norm = normalize_sse(family, response_bytes)
            else:
                norm = normalize_json(family, response_bytes)
            tokens = norm.tokens
            origin = getattr(norm.origin, "value", norm.origin)
            source = _USAGE_SOURCE.get(origin, "unavailable")
            status = getattr(norm.completeness, "value", norm.completeness)
            in_tok = tokens.total_input_tokens
            out_tok = tokens.total_output_tokens
            if status == "unavailable":
                # Response carried no usage: keep the prompt estimate for
                # input (labelled as such); output is unknown, not 0.
                est = _estimated_input(body)
                return AuditUsage(est, None, None, "estimated" if est is not None else "unavailable", "unavailable")
            if not billable:
                return AuditUsage(in_tok, out_tok, None, source, status)
            price = default_pricing_service().price_tokens(
                provider,
                model,
                uncached_input_tokens=tokens.uncached_input_tokens,
                output_tokens=tokens.total_output_tokens,
                cache_read_tokens=tokens.cache_read_tokens,
                cache_write_tokens_by_tier=(
                    dict(tokens.cache_write_tokens_by_tier or {}) or None
                ),
                strict=False,
            )
            cost_usd = (
                round(price.microdollars / 1_000_000, 6)
                if price.microdollars is not None
                else None
            )
            return AuditUsage(in_tok, out_tok, cost_usd, source, status)
        except Exception:  # noqa: BLE001 — audit path never raises
            est = _estimated_input(body)
            return AuditUsage(est, None, None, "estimated" if est is not None else "unavailable", "unavailable")

    estimate = _estimated_input(body)
    dispatched = bool(meta.get("attempts"))
    if decision == "blocked" and not dispatched:
        return AuditUsage(estimate, 0, None, "estimated", "no_upstream")
    return AuditUsage(estimate, None, None, "estimated" if estimate is not None else "unavailable", "unavailable")


def _audit_tokens_and_cost(**kwargs) -> tuple[Optional[int], Optional[int], Optional[float]]:
    """Back-compat 3-tuple view of :func:`_audit_usage`."""
    u = _audit_usage(**kwargs)
    return u.input_tokens, u.output_tokens, u.cost_usd


def _estimate_input_tokens_bounded(body: dict) -> int | None:
    """Pre-inference input-token estimate for ``insert_accepted``.

    Thin wrapper over the accounting estimator — kept named because
    ``insert_accepted`` writes it into ``tokens_before`` before any
    response bytes exist.
    """
    from app.runtime.accounting.estimator import estimate_tokens

    try:
        est = estimate_tokens(body) if body else None
    except Exception:
        return None
    return est.input_tokens if est else None


def _resolve_origin(db, workspace_id, origin):
    """Request origin for a row about to be written; drops the IP when the
    workspace turned off ``capture_client_ip``. Never raises."""
    from app.modules.guard.request_origin import current_origin
    resolved = origin or current_origin()
    if not resolved.client_ip:
        return resolved
    try:
        enabled = db.execute(
            text("SELECT capture_client_ip FROM guard_config WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        ).scalar()
    except Exception:  # noqa: BLE001 -- origin is best-effort metadata
        log.warning("guard.audit.capture_ip_lookup_failed")
        return resolved.without_ip()
    return resolved if enabled is not False else resolved.without_ip()


# ─── Public API ───────────────────────────────────────────────────────────────

def record(
    workspace_id: str, clerk_user_id: str, ai_tool: str, provider: str, model: str,
    decision: str, rule_id: str | None, duration_ms: int,
    *, body: dict, response_bytes: bytes | None, upstream: str | None = None,
    prompt_summary: str = "", user_email: str | None = None,
    conductai_run_id: str | None = None, conductai_workflow: str | None = None,
    conductai_workflow_id: str | None = None, hook_session_id: str | None = None,
    evaluated_rules: list[dict] | None = None, defense_score: int | None = None,
    routing_meta: dict | None = None,
    receipt_id: str | None = None,
    share_token_hash: str | None = None,
    execution_status: str | None = None,
    result_summary: str | None = None,
    # Phase 0 of #1959 fix: previously omitted, so successful Gateway rows
    # could not satisfy an exact agent-identity filter. Nullable to preserve
    # backward-compat for legacy callers that don't resolve an identity
    # (guard-mt-* member tokens, cedar-import, in-process calls without one).
    agent_identity_id: str | None = None,
    # Follow-up to #1971 — FastAPI request path (e.g. /proxy/anthropic/v1/messages
    # vs /gateway/v1/anthropic/v1/messages). Distinguishes legacy from new
    # Gateway traffic at query time. NULL for in-process callers.
    route: str | None = None,
    request_id: str | None = None,
    origin=None,
) -> None:
    """Background task — best-effort audit write, never blocks the response.

    Writes one row to guard_audit_events with tokens, cost, rule, decision,
    and provenance metadata. On BLOCK decisions, also fires a Slack notification
    via events.notify_guard_block (best-effort — swallows failures).

    `receipt_id` is a pre-minted row id so the caller can return
    `receipt_url` in the block response before this background task runs.
    `share_token_hash` (sha256 of a raw short-lived token) is populated
    only for trial calls, so the anonymous public receipt endpoint can
    authorize a stranger reading their own block."""
    if agent_identity_id is None:
        # PR-0.5b invariant — record() only writes source='gateway' rows,
        # and /gateway/v1/* auth is mandatory. A None here is a leaky
        # caller path that the counter surfaces so we can chase it.
        log.warning(
            "guard.audit.missing_agent_identity_id",
            writer="record",
            workspace_id=workspace_id,
            ai_tool=ai_tool,
        )
        try:
            from app.modules.guard.observability.metrics import GUARD_AUDIT_MISSING_AGENT_ID
            GUARD_AUDIT_MISSING_AGENT_ID.labels(writer="record").inc()
        except Exception:  # noqa: BLE001 — never let the counter break audit
            pass
    # Persist only redacted text: prompt/result summaries are derived from raw bodies (#2688).
    prompt_summary = scrub_text(prompt_summary) or ""
    result_summary = scrub_text(result_summary)
    evaluated_rules = scrub_json(evaluated_rules)
    db = SessionLocal()
    try:
        set_workspace_rls(db, workspace_id)
        usage = _audit_usage(
            provider=provider,
            model=model,
            body=body,
            response_bytes=response_bytes,
            routing_meta=routing_meta,
            execution_status=execution_status,
            operation=route,
            decision=decision,
        )
        in_tokens, out_tokens, cost_usd = usage.input_tokens, usage.output_tokens, usage.cost_usd
        # Mint id in Python — pgcrypto/gen_random_uuid isn't guaranteed to be
        # loaded on every deploy, so we don't rely on it. Caller may pre-mint
        # (block path) so the response can reference the row before the
        # background write lands.
        import uuid as _uuid
        from app.modules.guard.models import chain_begin, chain_seal_values, get_policy_hash
        from app.modules.guard.audit_chain import HASH_VERSION
        row_id = receipt_id or str(_uuid.uuid4())
        ws_uuid = _uuid.UUID(str(workspace_id))
        # Gateway rows join the workspace hash chain like hook/MCP rows. The
        # lock is taken last so it is held only for the insert + commit.
        policy_hash = get_policy_hash(db, ws_uuid)
        origin = _resolve_origin(db, workspace_id, origin)
        ts, prev_hash = chain_begin(db, ws_uuid)

        params = {
            "hostname": origin.hostname, "os_info": origin.os_info,
            "client_ip": origin.client_ip, "device_id": origin.device_id,
            "client_version": origin.client_version,
            "row_id": row_id,
            "request_id": request_id,
            "ws": workspace_id, "uid": clerk_user_id,
            "agent_id": agent_identity_id,
            "ai": ai_tool,
            "prov": provider, "model": model,
            "dec": decision, "rid": rule_id,
            "ts": ts,
            "tin": in_tokens, "tout": out_tokens, "dur": duration_ms,
            "usage_source": usage.source, "usage_status": usage.status,
            "cost": cost_usd,
            "summary": prompt_summary or upstream or "vendor",
            "email": user_email,
            "run_id": conductai_run_id,
            "workflow": conductai_workflow,
            "workflow_id": conductai_workflow_id,
            "hook_session_id": hook_session_id,
            "eval": json.dumps(evaluated_rules) if evaluated_rules else None,
            "score": defense_score,
            "routing": json.dumps(routing_meta) if routing_meta else None,
            "share_token_hash": share_token_hash,
            "execution_status": execution_status,
            "result_summary": result_summary,
            "route": route,
            "prev_hash": prev_hash, "policy_hash": policy_hash,
        }
        # Hash exactly the values this INSERT stores (same column names as the ORM model).
        params["entry_hash"] = chain_seal_values({
            "id": row_id, "request_id": request_id, "workspace_id": workspace_id,
            "clerk_user_id": clerk_user_id, "agent_identity_id": agent_identity_id,
            "ai_tool": ai_tool, "tool_call": None, "source": "gateway",
            "provider": provider, "model": model, "decision": decision, "rule_id": rule_id,
            "ts": ts, "tokens_before": in_tokens, "tokens_after": out_tokens,
            "usage_source": usage.source, "usage_status": usage.status,
            "duration_ms": duration_ms, "cost_usd_after": cost_usd,
            "input_summary": params["summary"], "user_email": user_email,
            "conductai_run_id": conductai_run_id, "conductai_workflow": conductai_workflow,
            "conductai_workflow_id": conductai_workflow_id, "hook_session_id": hook_session_id,
            "evaluated_rules": evaluated_rules if evaluated_rules else None,
            "defense_score": defense_score,
            "routing_meta": routing_meta if routing_meta else None,
            "share_token_hash": share_token_hash, "execution_status": execution_status,
            "result_summary": result_summary, "route": route,
            # hostname / os_info are inside hash v3; the other origin columns are not.
            "hostname": origin.hostname, "os_info": origin.os_info,
            "previous_hash": prev_hash, "policy_hash": policy_hash,
        })
        params["hash_version"] = HASH_VERSION
        db.execute(
            text("""
                INSERT INTO guard_audit_events (
                  id, request_id,
                  workspace_id, clerk_user_id, agent_identity_id, ai_tool, tool_call,
                  source, provider, model,
                  decision, rule_id, ts,
                  tokens_before, tokens_after, duration_ms,
                  usage_source, usage_status,
                  cost_usd_after, input_summary, user_email,
                  conductai_run_id, conductai_workflow, conductai_workflow_id,
                  hook_session_id,
                  evaluated_rules, defense_score,
                  routing_meta,
                  share_token_hash,
                  execution_status, result_summary,
                  route,
                  hostname, os_info, client_ip, device_id, client_version,
                  previous_hash, entry_hash, policy_hash, hash_version
                ) VALUES (
                  CAST(:row_id AS uuid), CAST(:request_id AS uuid),
                  :ws, :uid, CAST(:agent_id AS uuid), :ai, NULL,
                  'gateway', :prov, :model,
                  :dec, :rid, :ts,
                  :tin, :tout, :dur,
                  :usage_source, :usage_status,
                  :cost, :summary, :email,
                  :run_id, :workflow, :workflow_id,
                  :hook_session_id,
                  CAST(:eval AS jsonb), :score,
                  CAST(:routing AS jsonb),
                  :share_token_hash,
                  :execution_status, :result_summary,
                  :route,
                  :hostname, :os_info, :client_ip, :device_id, :client_version,
                  :prev_hash, :entry_hash, :policy_hash, :hash_version
                )
            """),
            params,
        )
        db.commit()

        if decision == "blocked":
            try:
                from app.modules.guard.routers.events import notify_guard_block
                _display_email = user_email
                if not _display_email and clerk_user_id:
                    try:
                        from app.core.auth import get_clerk_user_email as _get_email
                        _display_email = _get_email(clerk_user_id)
                    except Exception:
                        pass
                notify_guard_block(db, workspace_id, decision=decision, rule_id=rule_id,
                                   user_email=_display_email or "unknown user",
                                   provider=provider, source="gateway")
            except Exception:
                pass
    except Exception as e:
        # Phase 0 of #1959 — the swallow-and-log pattern was hiding real drops.
        # Bumping a labeled counter lets ops watch the aggregate rate without
        # exposing the exception message (avoids high-cardinality labels).
        try:
            from app.modules.guard.observability.metrics import GUARD_AUDIT_FAILED
            GUARD_AUDIT_FAILED.labels(reason="insert").inc()
        except Exception:
            pass
        log.warning("guard.proxy.audit_failed", err=str(e))
    finally:
        db.close()


# ─── Phase 1 of #1959 — durable inference audit primitives ────────────────────
#
# Two-phase writer: `insert_accepted()` before inference, `finalize()` after.
# Guarded by settings.guard_use_durable_audit; Phase 1 lands the primitives so
# tests and later phases can iterate without touching hot paths.
#
# Lifecycle:
#     insert_accepted() → lifecycle_state='accepted'  (accepted_at, lease_expires_at set)
#     finalize()        → lifecycle_state='finalized' (finalized_at, decision, tokens, cost set)
#
# Phase 4's reconciler scans the ix_guard_audit_events_accepted_lease partial
# index for rows still in 'accepted' past lease_expires_at, flips them to
# 'orphaned' or 'expired' depending on cause.
# ──────────────────────────────────────────────────────────────────────────────

def insert_accepted(
    workspace_id: str,
    clerk_user_id: str | None,
    ai_tool: str,
    provider: str,
    model: str,
    *,
    request_id: str,
    body: dict,
    prompt_summary: str = "",
    user_email: str | None = None,
    agent_identity_id: str | None = None,
    route: str | None = None,
    hook_session_id: str | None = None,
    routing_meta: dict | None = None,
    lease_seconds: int | None = None,
    receipt_id: str | None = None,
    # Phase 2: field coverage parity with record() for pre-inference-knowable
    # fields. evaluated_rules + defense_score belong on finalize() because
    # they're policy-eval outputs known post-inference.
    share_token_hash: str | None = None,
    conductai_run_id: str | None = None,
    conductai_workflow: str | None = None,
    conductai_workflow_id: str | None = None,
    blast_radius: dict | None = None,
    origin=None,
) -> str:
    """Write an 'accepted' row before inference. Returns the row id.

    Emits a row with lifecycle_state='accepted', accepted_at=now, and
    lease_expires_at=now+lease_seconds. Response-shaped fields (tokens,
    cost, response_bytes) stay NULL until finalize() runs.

    The row is NOT part of the hash chain yet (entry_hash NULL, hash_version
    default): its fields change at finalize(), so it is sealed there, or by the
    reconciler if it never finalizes. See docs/audit-log-verification.md.

    Decision starts as 'accepted' — the caller flips it to
    'allowed' | 'blocked' | 'warned' via finalize().

    Idempotent on request_id via ux_guard_audit_events_request_id (partial
    unique). A duplicate insert raises IntegrityError; callers should treat
    that as "another worker already accepted this request" and continue.

    Raises IntegrityError on request_id collision. Any other failure is
    logged and re-raised — unlike record(), this writer is on the critical
    path and cannot silently swallow.
    """
    from app.core.config import settings
    import uuid as _uuid

    prompt_summary = scrub_text(prompt_summary) or ""
    blast_radius = scrub_json(blast_radius)
    lease = lease_seconds if lease_seconds is not None else settings.guard_durable_audit_lease_seconds
    now = datetime.now(timezone.utc)
    row_id = receipt_id or str(_uuid.uuid4())
    input_tokens = _estimate_input_tokens_bounded(body) if body else None

    if agent_identity_id is None:
        # PR-0.5b invariant — same as record(): source='gateway' hardcoded,
        # auth mandatory upstream, so None is a writer path bug.
        log.warning(
            "guard.audit.missing_agent_identity_id",
            writer="insert_accepted",
            workspace_id=workspace_id,
            ai_tool=ai_tool,
            request_id=request_id,
        )
        try:
            from app.modules.guard.observability.metrics import GUARD_AUDIT_MISSING_AGENT_ID
            GUARD_AUDIT_MISSING_AGENT_ID.labels(writer="insert_accepted").inc()
        except Exception:  # noqa: BLE001
            pass

    db = SessionLocal()
    try:
        set_workspace_rls(db, workspace_id)
        origin = _resolve_origin(db, workspace_id, origin)
        db.execute(
            text("""
                INSERT INTO guard_audit_events (
                  id,
                  workspace_id, clerk_user_id, agent_identity_id, ai_tool, tool_call,
                  source, provider, model,
                  decision, rule_id, ts,
                  tokens_before,
                  usage_source, usage_status,
                  input_summary, user_email,
                  hook_session_id,
                  routing_meta,
                  route,
                  request_id,
                  lifecycle_state,
                  accepted_at,
                  lease_expires_at,
                  share_token_hash,
                  conductai_run_id,
                  conductai_workflow,
                  conductai_workflow_id,
                  blast_radius,
                  hostname, os_info, client_ip, device_id, client_version
                ) VALUES (
                  CAST(:row_id AS uuid),
                  :ws, :uid, CAST(:agent_id AS uuid), :ai, NULL,
                  'gateway', :prov, :model,
                  'accepted', NULL, :ts,
                  :tin,
                  :usage_source, 'pending',
                  :summary, :email,
                  :hook_session_id,
                  CAST(:routing AS jsonb),
                  :route,
                  CAST(:request_id AS uuid),
                  'accepted',
                  :accepted_at,
                  :lease_expires_at,
                  :share_token_hash,
                  :run_id,
                  :workflow,
                  :workflow_id,
                  CAST(:blast_radius AS jsonb),
                  :hostname, :os_info, :client_ip, :device_id, :client_version
                )
            """),
            {
                "row_id": row_id,
                "ws": workspace_id, "uid": clerk_user_id,
                "agent_id": agent_identity_id,
                "ai": ai_tool,
                "prov": provider, "model": model,
                "ts": now,
                "tin": input_tokens,
                # Pre-dispatch value is a prompt estimate, not consumption.
                "usage_source": "estimated" if input_tokens is not None else None,
                "summary": prompt_summary or "vendor",
                "email": user_email,
                "hook_session_id": hook_session_id,
                "routing": json.dumps(routing_meta) if routing_meta else None,
                "route": route,
                "request_id": request_id,
                "accepted_at": now,
                "lease_expires_at": now + timedelta(seconds=lease),
                "share_token_hash": share_token_hash,
                "run_id": conductai_run_id,
                "workflow": conductai_workflow,
                "workflow_id": conductai_workflow_id,
                "blast_radius": json.dumps(blast_radius) if blast_radius else None,
                "hostname": origin.hostname, "os_info": origin.os_info,
                "client_ip": origin.client_ip, "device_id": origin.device_id,
                "client_version": origin.client_version,
            },
        )
        db.commit()
        return row_id
    except Exception:
        db.rollback()
        try:
            from app.modules.guard.observability.metrics import GUARD_AUDIT_FAILED
            GUARD_AUDIT_FAILED.labels(reason="insert_accepted").inc()
        except Exception:
            pass
        raise
    finally:
        db.close()


def finalize(
    row_id: str,
    workspace_id: str,
    *,
    decision: str,
    provider: str,
    model: str,
    body: dict,
    response_bytes: bytes | None,
    duration_ms: int,
    rule_id: str | None = None,
    routing_meta: dict | None = None,
    execution_status: str | None = None,
    result_summary: str | None = None,
    # Phase 2: policy-eval outputs known only post-inference. These
    # complete record()'s field coverage for the durable path.
    evaluated_rules: list[dict] | None = None,
    defense_score: int | None = None,
    user_email: str | None = None,
    rule_message: str | None = None,
    clerk_user_id: str | None = None,
    ai_tool: str | None = None,
) -> bool:
    """Flip an 'accepted' row to 'finalized' with the real outcome.

    Returns True when the row was updated, False when no row matched (either
    the id doesn't exist, or the row was already finalized/expired). The
    WHERE clause pinning lifecycle_state='accepted' guarantees we never
    regress a finalized row back to a pending state — the reconciler in
    Phase 4 depends on this invariant.

    Response-derived fields (tokens, cost) are best-effort. On parse failure
    the row still gets lifecycle_state='finalized' and finalized_at=now so
    the reconciler doesn't treat the row as orphaned; downstream analytics
    read tokens as NULL for those rows.
    """
    result_summary = scrub_text(result_summary)
    rule_message = scrub_text(rule_message)
    evaluated_rules = scrub_json(evaluated_rules)
    usage = _audit_usage(
        provider=provider,
        model=model,
        body=body,
        response_bytes=response_bytes,
        routing_meta=routing_meta,
        execution_status=execution_status,
        decision=decision,
    )
    in_tokens, out_tokens, cost_usd = usage.input_tokens, usage.output_tokens, usage.cost_usd

    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        set_workspace_rls(db, workspace_id)
        # Seal the row into the workspace chain now that its fields are final.
        # Lock first (same order as the reconciler), stamp ts under the lock so
        # (ts, id) order matches chain order; accepted_at keeps the request start.
        from app.modules.guard.audit_chain import HASH_VERSION
        from app.modules.guard.models import chain_begin, chain_seal_stored_row
        seal_ts, prev_hash = chain_begin(db, uuid.UUID(str(workspace_id)))
        result = db.execute(
            text("""
                UPDATE guard_audit_events
                SET lifecycle_state  = 'finalized',
                    ts               = :seal_ts,
                    previous_hash    = :prev_hash,
                    hash_version     = :hash_version,
                    finalized_at     = :finalized_at,
                    decision         = :decision,
                    model            = COALESCE(:model, model),
                    rule_id          = :rule_id,
                    rule_message     = COALESCE(:rule_message, rule_message),
                    duration_ms      = :duration_ms,
                    tokens_before    = :tin,
                    tokens_after     = :tout,
                    usage_source     = :usage_source,
                    usage_status     = :usage_status,
                    cost_usd_after   = :cost,
                    routing_meta     = CAST(:routing AS jsonb),
                    execution_status = :execution_status,
                    result_summary   = :result_summary,
                    evaluated_rules  = COALESCE(CAST(:eval AS jsonb), evaluated_rules),
                    defense_score    = COALESCE(:score, defense_score),
                    user_email       = COALESCE(:user_email, user_email)
                WHERE id = CAST(:row_id AS uuid)
                  AND lifecycle_state = 'accepted'
            """),
            {
                "row_id": row_id,
                "seal_ts": seal_ts,
                "prev_hash": prev_hash,
                "hash_version": HASH_VERSION,
                "finalized_at": now,
                "decision": decision,
                # #2403 item 6: the served model. The accepted row carried
                # the requested alias; routing_meta.gateway_profile keeps it.
                "model": model,
                "rule_id": rule_id,
                "duration_ms": duration_ms,
                "tin": in_tokens,
                "tout": out_tokens,
                "usage_source": usage.source,
                "usage_status": usage.status,
                "cost": cost_usd,
                "routing": json.dumps(routing_meta) if routing_meta else None,
                "execution_status": execution_status,
                "result_summary": result_summary,
                "eval": json.dumps(evaluated_rules) if evaluated_rules else None,
                "score": defense_score,
                "user_email": user_email,
                "rule_message": rule_message,
            },
        )
        _updated = result.rowcount == 1
        if _updated:
            chain_seal_stored_row(db, row_id)
        db.commit()  # also releases the chain lock when nothing matched

        # Gap #2 from Phase 1 self-review — mirror record()'s behavior: fire
        # the Slack block notifier post-commit when the finalized decision is
        # a block. Best-effort, swallowed on failure so the return value
        # still reflects whether the row was updated.
        if _updated and decision == "blocked":
            try:
                from app.modules.guard.routers.events import notify_guard_block
                _display_email = user_email
                if not _display_email and clerk_user_id:
                    try:
                        from app.core.auth import get_clerk_user_email as _get_email
                        _display_email = _get_email(clerk_user_id)
                    except Exception:
                        pass
                notify_guard_block(
                    db, workspace_id,
                    decision=decision,
                    rule_id=rule_id,
                    user_email=_display_email or "unknown user",
                    provider=provider,
                    source="gateway",
                )
            except Exception:
                pass

        # Post-P1-review Finding 2 (recovery semantics): when the row
        # was already flipped to orphaned/expired by the reconciler, the
        # UPDATE returns rowcount=0 and we lose the real outcome. Log
        # this explicitly and bump the anomaly counter so ops sees the
        # tail — the fix is NOT to allow orphaned→finalized (mutable
        # terminal states hurt auditability), but to keep the lease
        # correct so this rarely happens. See guard_durable_audit_lease
        # _seconds default of 630s + the streaming heartbeat.
        if not _updated:
            try:
                from app.modules.guard.observability.metrics import GUARD_AUDIT_FAILED
                GUARD_AUDIT_FAILED.labels(reason="late_finalize").inc()
            except Exception:
                pass
            log.warning(
                "guard.audit.late_finalize",
                row_id=row_id,
                workspace_id=workspace_id,
                decision=decision,
            )
        return _updated
    except Exception:
        db.rollback()
        try:
            from app.modules.guard.observability.metrics import GUARD_AUDIT_FAILED
            GUARD_AUDIT_FAILED.labels(reason="finalize").inc()
        except Exception:
            pass
        raise
    finally:
        db.close()


def renew_lease(
    row_id: str,
    workspace_id: str,
    *,
    additional_seconds: int,
) -> bool:
    """Extend an in-flight row's lease_expires_at.

    Called by the streaming path every guard_durable_audit_stream_renew
    _seconds while chunks flow so a legitimate long request never trips
    the Phase 4 reconciler mid-stream (P1 review Finding 2 + Finding 4).

    Returns True if the row still exists and was in 'accepted' state;
    False if it was already orphaned/finalized (nothing to renew). Silent
    on any exception — this is a best-effort heartbeat, the actual write
    always wins via the finalize() UPDATE.
    """
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        set_workspace_rls(db, workspace_id)
        result = db.execute(
            text("""
                UPDATE guard_audit_events
                SET lease_expires_at = :new_lease
                WHERE id = CAST(:row_id AS uuid)
                  AND lifecycle_state = 'accepted'
            """),
            {
                "row_id": row_id,
                "new_lease": now + timedelta(seconds=additional_seconds),
            },
        )
        db.commit()
        return (result.rowcount or 0) == 1
    except Exception:
        db.rollback()
        try:
            from app.modules.guard.observability.metrics import GUARD_AUDIT_FAILED
            GUARD_AUDIT_FAILED.labels(reason="renew_lease").inc()
        except Exception:
            pass
        log.warning("guard.audit.renew_lease_failed", row_id=row_id)
        return False
    finally:
        db.close()
