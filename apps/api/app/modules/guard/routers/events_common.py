"""ConductGuard events — shared schemas, scoping and serialization helpers."""

import ipaddress
from datetime import datetime, timezone
from uuid import UUID
from typing import Literal
import structlog
from fastapi import Request
from pydantic import BaseModel, Field, PrivateAttr, model_validator
from app.modules.guard.adoption_metrics_constants import DECISION_MS_MAX
from app.modules.guard.session_usage import UsageSlice
from app.core.config import settings
from app.models.workspace import Workspace
from app.modules.guard.audit_redaction import scrub_json, scrub_text
from app.modules.guard.models import GuardAuditEvent
from app.modules.guard.usage_fold import fold_value

log = structlog.get_logger("app.modules.guard.routers.events")


def _parse_cidrs(raw: str | None, label: str) -> list[ipaddress._BaseNetwork]:
    out: list[ipaddress._BaseNetwork] = []
    for chunk in (raw or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            out.append(ipaddress.ip_network(chunk, strict=False))
        except ValueError:
            log.warning("guard.events.trusted_proxy_cidr_invalid", setting=label, cidr=chunk)
    return out


def _trusted_cidrs() -> list[ipaddress._BaseNetwork]:
    """Parsed TRUSTED_PROXY_CIDRS. Small enough to recompute per call — the
    hot path here is DB-bound, not this.
    """
    return _parse_cidrs(settings.trusted_proxy_cidrs, "trusted_proxy_cidrs")


def _parse_ip(value: str | None):
    try:
        return ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None


def _xff_hops(request: Request) -> list[str]:
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    return [h.strip() for h in xff.split(",") if h.strip()]


def _cf_connecting_ip(request: Request, trusted: list) -> str | None:
    """CF-Connecting-IP, honoured only from a trusted immediate peer.

    The header is client-controlled unless the request really came through
    Cloudflare, so: (1) the TCP peer must be in TRUSTED_PROXY_CIDRS; (2) when
    CLOUDFLARE_PROXY_CIDRS is set, the right-most non-trusted X-Forwarded-For
    hop (the address that connected to our proxy) must be a Cloudflare range.
    """
    peer = _parse_ip(request.client.host if request.client else None)
    if peer is None or not any(peer in net for net in trusted):
        return None
    value = _parse_ip(request.headers.get("cf-connecting-ip"))
    if value is None:
        return None
    cloudflare = _parse_cidrs(getattr(settings, "cloudflare_proxy_cidrs", ""), "cloudflare_proxy_cidrs")
    if cloudflare:
        edge = next((ip for hop in reversed(_xff_hops(request))
                     if (ip := _parse_ip(hop)) is not None and not any(ip in n for n in trusted)), None)
        if edge is None or not any(edge in net for net in cloudflare):
            log.warning("guard.events.cf_connecting_ip_rejected", reason="edge_not_cloudflare")
            return None
    return str(value)


def _client_ip_from(request: Request) -> str | None:
    """Extract the caller's IP, respecting only configured trusted proxies
    (audit S12 — same rule as /guard/trial/*).

    Without TRUSTED_PROXY_CIDRS, ignore X-Forwarded-For and CF-Connecting-IP
    entirely and use request.client.host — blindly trusting them lets any
    anonymous caller forge the recorded IP. With CIDRs set, prefer a verified
    CF-Connecting-IP, else walk XFF right-to-left and return the first
    non-trusted hop.
    """
    trusted = _trusted_cidrs()
    if not trusted:
        from app.core.client_ip import peer_ip
        return peer_ip(request)
    cf_ip = _cf_connecting_ip(request, trusted)
    if cf_ip:
        return cf_ip
    hops = _xff_hops(request)
    if not hops:
        return request.client.host if request.client else None
    for hop in reversed(hops):
        ip = _parse_ip(hop)
        if ip is None:
            continue
        if not any(ip in net for net in trusted):
            return hop
    log.warning("guard.events.all_xff_hops_trusted", xff=",".join(hops))
    return hops[0]


SSE_POLL_INTERVAL = 2    # seconds between DB polls


SSE_MAX_DURATION  = 300  # reconnect after 5 min


def _org_ws_subquery(db, workspace_id: str):
    """Return a subquery containing only the requested workspace_id.

    Historically this helper broadened queries to every workspace in the same
    org (or every workspace the current user owned when no org was set). That
    broadening silently mixed data across tenants on every list endpoint — see
    issue #1564. Strict single-workspace scoping is the only safe default.

    Legitimate cross-workspace rollups (e.g. an org-admin "all workspaces
    spend" view) must be built as explicit /org/* endpoints gated on
    `guard.*.view_all` permissions — never as silent broadening here.
    """
    import uuid as _uuid
    ws_uuid = _uuid.UUID(workspace_id)
    return db.query(Workspace.id).filter(Workspace.id == ws_uuid)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class HookEvent(BaseModel):
    _session_usage: dict | None = PrivateAttr(default=None)
    workspace_id: str
    clerk_user_id: str | None = None
    session_id: str | None = None
    user_email: str | None = None
    ai_tool: str                      # claude_code | claude_chat | claude_desktop | claude_work | codex | codex_cli | codex_chat | cursor | copilot | windsurf | gemini
    tool_call: str                    # bash | edit | write | read
    input_summary: str | None = None
    input_summary_encoding: str | None = None
    decision: str                     # allowed | blocked | warned | approval
    rule_id: str | None = None
    rule_message: str | None = None
    tokens_before: int | None = None
    tokens_after: int | None = None
    tokens_saved: int | None = None
    cost_usd_before: float | None = None
    cost_usd_after: float | None = None
    conductai_run_id: str | None = None
    conductai_workflow: str | None = None
    duration_ms: int | None = None
    tool_use_id: str | None = None
    hook_session_id: str | None = None
    blast_radius: dict | None = None
    os_info: str | None = None
    hostname: str | None = None
    # Request origin (#origin): optional, untrusted, capped and sanitised at ingest.
    device_id: str | None = None
    client_version: str | None = None
    discovery_device_id: UUID | None = None
    discovery_installation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    goal_id:   str | None = None
    goal_name: str | None = None
    # #1150 phase 1 — layered verdict envelope; hooks may forward the same shape
    evaluated_rules: list[dict] | None = None
    defense_score: int | None = None
    # #1712 Track 1 — hook-side pre-minted receipt id. When present the
    # audit row's PK is set to this uuid so the URL the hook printed to
    # stderr resolves to the row we just wrote. Optional; when absent the
    # row gets its usual server-generated uuid and no receipt is emitted.
    receipt_id: str | None = None
    # #2384 — set by the CLI PostToolUse scan; stored in routing_meta.content_source.
    content_source: Literal["user", "tool_result", "tool_description"] | None = None
    # #2682 — milliseconds the hook spent evaluating policy before the tool ran. Distinct from
    # duration_ms (the tool's own run time, reported after execution).
    decision_ms: int | None = Field(default=None, ge=0, le=DECISION_MS_MAX)


class UsageUpdate(BaseModel):
    workspace_id: str
    hook_session_id: str
    tool_name: str | None = None
    tokens_input: int | None = Field(default=None, ge=0, le=2**31 - 1, strict=True)
    tokens_output: int | None = Field(default=None, ge=0, le=2**31 - 1, strict=True)
    tool_use_id: str | None = None
    duration_ms: int | None = None
    ai_tool: str | None = None   # for pricing
    blast_radius: dict | None = None
    execution_status: str | None = None   # success | error | timeout
    result_summary: str | None = None
    # #2168/#2169 — gateway tool-call correlation id (16 hex); invalid values are ignored.
    correlation_id: str | None = Field(default=None, max_length=64)
    # Origin fields the CLI also sends here; accepted so they are not silently dropped.
    hostname: str | None = None
    os_info: str | None = None
    device_id: str | None = None
    client_version: str | None = None


class UsageOut(BaseModel):
    updated: bool


class EventOut(BaseModel):
    id: str
    workspace_id: str
    agent_identity_id: str | None = None
    clerk_user_id: str | None
    session_id: str | None
    hook_session_id: str | None = None
    hostname: str | None = None
    os_info: str | None = None
    device_id: str | None = None
    client_version: str | None = None
    client_ip: str | None = None
    user_email: str | None
    ai_tool: str
    tool_call: str | None
    source: str = "hook"
    provider: str | None = None
    model: str | None = None
    input_summary: str | None
    decision: str
    rule_id: str | None
    rule_message: str | None
    tokens_before: int | None
    tokens_after: int | None
    tokens_saved: int | None
    cost_usd_before: float | None
    cost_usd_after: float | None
    conductai_run_id: str | None
    conductai_workflow: str | None
    conductai_workflow_id: str | None = None
    duration_ms: int | None
    execution_status: str | None = None
    result_summary: str | None = None
    blast_radius: dict | None = None
    ts: str
    entry_hash: str | None = None
    policy_hash: str | None = None
    goal_id:   str | None = None
    goal_name: str | None = None
    # #1150 phase 1 — layered verdict envelope (nullable for pre-migration rows)
    evaluated_rules: list[dict] | None = None
    defense_score: int | None = None
    routing_meta: dict | None = None
    federation: dict | None = None
    # Added by #1973 — FastAPI request path (e.g. /gateway/v1/anthropic/v1/messages).
    # NULL for in-process callers that never had an HTTP route.
    route: str | None = None
    # Added by #1959 Phase 3 — durable audit lifecycle. NULL for legacy
    # single-phase rows; populated for two-phase writes from
    # audit.insert_accepted() / audit.finalize().
    lifecycle_state: str | None = None
    accepted_at: str | None = None
    finalized_at: str | None = None
    lease_expires_at: str | None = None
    request_id: str | None = None
    # #2069 — provenance of tokens_before/after. NULL = legacy row (unknown).
    usage_source: str | None = None
    usage_status: str | None = None


class RuleFireOut(BaseModel):
    """#1755 Slice 2 — safe projection of a rule firing for the Policies UI
    'Recent Firings' panel. Property 9: raw input_summary NEVER surfaces —
    the field is routed through ``redact_secrets`` before serialization
    and augmented with a hash prefix + size hint so consumers can dedupe
    without needing the raw content."""
    id: str
    ts: str
    rule_id: str | None
    decision: str
    tool_call: str | None = None
    source: str
    ai_tool: str
    # Redacted preview (matched-span shape, credentials + emails/SSNs masked).
    input_summary_redacted: str | None = None
    # sha256 of the raw input_summary, first 16 hex chars — dedupe without leaking payload.
    input_hash_prefix: str | None = None
    input_size_bytes: int = 0


def _end_of_day_if_bare(dt):
    """Bare-date `until` like `2026-08-27` parses to midnight → `ts <= that`
    excludes the whole day. When time component is exactly midnight, extend
    to end-of-day so bare-date filters are inclusive."""
    from datetime import time as _time
    if dt is None or dt.time() != _time(0, 0, 0, 0):
        return dt
    return dt.replace(hour=23, minute=59, second=59, microsecond=999999)


def client_usage_provenance(tokens_in: int | None, tokens_out: int | None) -> tuple[str | None, str | None]:
    """(usage_source, usage_status) for hook/CLI-reported counts (#2069).

    Client-reported counts are never provider-verified. Rows with no counts
    get (None, None): nothing observed, so no LLM usage is claimed (MCP and
    tool-call decisions stay this way). A missing side stays NULL.
    """
    if tokens_in is None and tokens_out is None:
        return None, None
    return "client_reported", ("complete" if None not in (tokens_in, tokens_out) else "partial")


def _event_to_dict(e: GuardAuditEvent) -> dict:
    from app.modules.auth.federation.attribution import attribution
    return {
        "id": str(e.id),
        "workspace_id": str(e.workspace_id),
        "agent_identity_id": getattr(e, "agent_identity_id", None),  # column not yet migrated on prod
        "clerk_user_id": e.clerk_user_id,
        "session_id": str(e.session_id) if e.session_id else None,
        "hook_session_id": e.hook_session_id,
        "hostname": e.hostname,
        "os_info": e.os_info,
        "device_id": e.device_id,
        "client_version": e.client_version,
        "client_ip": e.client_ip,
        "user_email": e.user_email,
        "ai_tool": e.ai_tool,
        "tool_call": e.tool_call,
        "source": e.source or "hook",
        "provider": e.provider,
        "model": e.model,
        "input_summary": scrub_text(e.input_summary),
        "decision": e.decision,
        "rule_id": e.rule_id,
        "rule_message": scrub_text(e.rule_message),
        "tokens_before": fold_value(e, "tokens_before"),
        "tokens_after": fold_value(e, "tokens_after"),
        "tokens_saved": fold_value(e, "tokens_saved"),
        "cost_usd_before": fold_value(e, "cost_usd_before"),
        "cost_usd_after": fold_value(e, "cost_usd_after"),
        "conductai_run_id": e.conductai_run_id,
        "conductai_workflow": e.conductai_workflow,
        "conductai_workflow_id": e.conductai_workflow_id,
        "duration_ms": fold_value(e, "duration_ms"),
        "execution_status": fold_value(e, "execution_status"),
        "result_summary": scrub_text(fold_value(e, "result_summary")),
        "blast_radius": scrub_json(fold_value(e, "blast_radius")),
        "ts": e.ts.isoformat(),
        "entry_hash": e.entry_hash,
        "evaluated_rules": e.evaluated_rules,
        "defense_score": e.defense_score,
        "routing_meta": getattr(e, "routing_meta", None),
        "federation": attribution(getattr(e, "routing_meta", None)),
        "route": getattr(e, "route", None),
        "lifecycle_state": getattr(e, "lifecycle_state", None),
        "accepted_at": getattr(e, "accepted_at", None) and getattr(e, "accepted_at").isoformat(),
        "finalized_at": getattr(e, "finalized_at", None) and getattr(e, "finalized_at").isoformat(),
        "lease_expires_at": getattr(e, "lease_expires_at", None) and getattr(e, "lease_expires_at").isoformat(),
        "request_id": getattr(e, "request_id", None) and str(getattr(e, "request_id")),
        "usage_source": fold_value(e, "usage_source"),
        "usage_status": fold_value(e, "usage_status"),
        "policy_hash": e.policy_hash,
        "goal_id": e.goal_id,
        "goal_name": e.goal_name,
    }


class SessionUsageReport(BaseModel):
    workspace_id: UUID
    hook_session_id: UUID
    snapshot_id: UUID
    observed_at: datetime
    input_tokens: int = Field(ge=0, le=2**31 - 1, strict=True)
    output_tokens: int = Field(ge=0, le=2**31 - 1, strict=True)
    ai_tool: Literal["copilot-cli", "codex", "codex-cli", "codex-desktop", "claude-code"] = "copilot-cli"
    usage: list[UsageSlice] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def usage_matches_totals(self):
        if self.usage is not None and (
            sum(p.input_tokens for p in self.usage) != self.input_tokens
            or sum(p.output_tokens for p in self.usage) != self.output_tokens
        ):
            raise ValueError("usage slices must match reported token totals")
        return self


class BatchEventIn(BaseModel):
    events: list[HookEvent]
