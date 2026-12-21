import hmac
import os

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import structlog
from app.core.config import settings
from app.core.logging import setup_logging
from app.middleware.logging import LoggingMiddleware
from app.middleware.gateway_route_constants import ENV_MODE as GATEWAY_ROUTE_ENV_MODE
from app.middleware.gateway_routes import GatewayRouteAllowlistMiddleware, parse_mode as parse_gateway_route_mode
from app.routers import credentials, email_templates, env_vars as env_vars_router, env_vars_inventory as env_vars_inventory_router, env_vars_reveal as env_vars_reveal_router, environments, playbooks, projects, runs, webhooks, workflow_versions, workflows
from app.routers.playbooks import catalog_router as playbooks_catalog_router
from app.routers.eval import router as eval_router
from app.routers.insights import router as insights_router
from app.modules.guard.routers import config as guard_config
from app.modules.guard.routers import members as guard_members
from app.modules.guard.routers import policies as guard_policies
from app.modules.guard.routers import durable_audit as guard_durable_audit
from app.modules.guard.routers import events as guard_events
from app.modules.guard.routers import audit_retention as guard_audit_retention
from app.modules.guard.routers import spend as guard_spend
from app.modules.guard.routers import savings as guard_savings
from app.modules.guard.routers import rate_limits as guard_rate_limits
from app.modules.guard.routers import developer_tools as guard_developer_tools
from app.modules.guard.routers import token_guardrails as guard_token_guardrails
from app.modules.guard.routers import notifications as guard_notifications
from app.modules.guard.routers import alerts as guard_alerts
from app.modules.guard.routers import trial as guard_trial
from app.modules.entitlements import router as entitlements_router
from app.modules.guard.routers import inbox as guard_inbox
from app.modules.guard.routers import approvals as guard_approvals
from app.modules.guard.routers import approvals_requester as guard_approvals_requester
from app.modules.guard.routers import fixture_approvals as guard_fixture_approvals
from app.modules.guard.routers import blocks as guard_blocks
from app.modules.guard.routers import session_reports as guard_session_reports
from app.modules.guard.routers import mcp as guard_mcp
from app.modules.guard.routers import audit_keys as guard_audit_keys
from app.modules.guard.routers import proxy as guard_proxy
from app.modules.guard.routers import gateway_proxy
from app.modules.guard.routers import ws as guard_ws
from app.modules.guard.routers import signing_key as guard_signing_key
from app.modules.guard.routers import sessions as guard_sessions
from app.modules.guard.routers import discovery as guard_discovery
from app.modules.guard.routers import memory_search as guard_memory_search
from app.modules.guard.routers import verify as guard_verify
from app.modules.guard.routers import adoption_metrics as guard_adoption_metrics
from app.modules.guard.routers import knowledge_search as guard_knowledge_search
from app.modules.glens.routers import chat as glens_chat
from app.modules.glens.routers import config as glens_config
from app.modules.glens.routers import feedback as glens_feedback
from app.modules.glens.routers import opener as glens_opener
from app.modules.glens.routers import policy as glens_policy
from app.modules.glens.routers import session_stream as glens_session_stream
from app.modules.glens.routers import sessions as glens_sessions
from app.modules.glens.actor import routes as glens_actor_routes
from app.modules.glens.routers import lens_sessions as glens_lens_sessions
from app.mcp import http as mcp_http
from app.tools import registrations as _tool_registrations  # noqa: F401  # side-effect: populate default_registry
from app.modules.telemetry import routes as telemetry_routes
from app.routers.organizations import router as organizations_router
from app.routers.workspaces import router as workspaces_router
from app.routers.workspace_llm_primitives import router as workspace_llm_primitives_router
from app.routers.gateways import router as gateway_profiles_router
from app.routers.gateway_profiles_v2 import router as gateway_profiles_v2_router
from app.routers.report_layouts import router as report_layouts_router
from app.routers.workspace_projects import router as workspace_projects_router, audit_router as audit_log_router, preferences_router as workspace_preferences_router, notifications_router
from app.routers.runs_workspace import workspace_runs_router
from app.routers.rbac import router as rbac_router, me_router as me_rbac_router
from app.routers.mcp import router as mcp_router
from app.routers.mcp_servers import router as mcp_servers_router
from app.routers.generate import router as generate_router
from app.routers.compliance import router as compliance_router
from app.routers.cedar_import import router as cedar_import_router
from app.routers.okta_sync import router as okta_sync_router
from app.modules.auth.federation.router import router as federation_router
from app.modules.auth.federation.delegation_router import router as federation_delegation_router
from app.modules.auth.federation.management import router as federation_management_router
from app.routers.whoami import router as whoami_router
from app.routers.governance import router as governance_router
from app.contracts.router import router as contracts_router
from app.routers.sdd import router as sdd_router
from app.routers.session_reports import router as session_reports_router
from app.routers.team_memory import router as team_memory_router
from app.routers.meta import router as meta_router
from app.routers.share import router as share_router
from app.modules.agent_identity.router import router as agent_identity_router
from app.modules.auth.cli_token import router as cli_auth_router
from app.modules.auth.oauth import (
    router as oauth_router,
    well_known_router as oauth_well_known_router,
    legacy_token_router as oauth_legacy_token_router,
)
from app.routers.team_os import router as team_os_router

setup_logging()
log = structlog.get_logger(__name__)

if settings.sentry_dsn:
    import sentry_sdk
    from app.core.telemetry import event_scrubber
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        integrations=[FastApiIntegration(), StarletteIntegration()],
        traces_sample_rate=0.1,
        environment=settings.environment,
        release=settings.app_version,
        event_scrubber=event_scrubber(),
    )

# Hosted environments don't publish the API map (/docs, /redoc, /openapi.json): a 2026-12-20 scan started there.
_DOCS = {} if settings.api_docs_public else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="Marshal API", version="0.1.0", **_DOCS)

_STATIC = Path(__file__).parent / "static"

@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.png", include_in_schema=False)
async def favicon():
    return FileResponse(_STATIC / "favicon.png", media_type="image/png")


def _metrics_token_ok(request: Request) -> bool:
    """True if the caller may read metrics. Constant-time token compare;
    empty configured token refuses everyone outside local/development."""
    if settings.environment in ("local", "development"):
        return True
    _tok = (settings.metrics_token or "").strip()
    _hdr = (request.headers.get("x-metrics-token") or "").strip()
    if not _tok:
        return False
    return hmac.compare_digest(_hdr.encode("utf-8"), _tok.encode("utf-8"))


@app.get("/metrics", include_in_schema=False)
async def metrics(request: Request):
    """Prometheus scrape endpoint. Audit O01 — was fully public.

    Gated by header `X-Metrics-Token` matching `settings.metrics_token`.
    Empty token in production refuses all callers (fail-closed). Local /
    development still open so devs can `curl /metrics` without extra setup.
    """
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
    from starlette.responses import Response as _Response

    if not _metrics_token_ok(request):
        return JSONResponse(status_code=401, content={"detail": "metrics_token_required"})
    return _Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/admin/cache-stats", include_in_schema=False)
async def cache_stats(request: Request):
    """Dump the in-process cache/bus/admission counters as JSON.

    Same auth model as ``/metrics``: gated by ``X-Metrics-Token`` in
    production (fail-closed when ``METRICS_TOKEN`` env is empty),
    open in local/development. Not intended for scraping — a lower-
    frequency ``curl`` for eyeballing warmup + hit rate. Prometheus
    wiring is a separate PR if we want dashboards.

    Response shape:
        {
          "auth_cache":              {...} | null,
          "effective_policy_cache":  {...} | null,
          "invalidation_bus":        {...} | null,
          "budget_ledger":           {...} | null,
          "admission": {
              "gateway": {...},
              "mcp":     {...},
          }
        }

    A ``null`` value means the singleton has not been initialised in
    this worker (usually: the kill switch is off, or the init call
    was skipped on startup for this surface).
    """
    if not _metrics_token_ok(request):
        return JSONResponse(status_code=401, content={"detail": "metrics_token_required"})

    def _safe(fn):
        try:
            return fn()
        except Exception as _e:  # noqa: BLE001
            return {"error": str(_e)}

    def _auth_stats():
        from app.core.auth_cache import get_auth_cache
        c = get_auth_cache()
        return c.stats() if c is not None else None

    def _policy_stats():
        from app.core.effective_policy_cache import get_effective_policy_cache
        c = get_effective_policy_cache()
        return c.stats() if c is not None else None

    def _bus_stats():
        from app.core.invalidation_bus import get_bus
        return get_bus().stats()

    def _ledger_stats():
        from app.core.budget_ledger import get_budget_ledger
        return get_budget_ledger().stats()

    def _admission_stats():
        from app.core.admission import stats as _s
        return {"gateway": _s("gateway"), "mcp": _s("mcp")}

    return {
        "auth_cache":             _safe(_auth_stats),
        "effective_policy_cache": _safe(_policy_stats),
        "invalidation_bus":       _safe(_bus_stats),
        "budget_ledger":          _safe(_ledger_stats),
        "admission":              _safe(_admission_stats),
    }

_origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
if not _origins:
    log.warning("cors.no_origins_configured", msg="ALLOWED_ORIGINS is empty — all cross-origin requests blocked. Set ALLOWED_ORIGINS in .env to enable CORS.")

app.add_middleware(LoggingMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,  # empty list = block all cross-origin requests
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    # Audit export (#2385): browsers only expose these to cross-origin JS if listed.
    expose_headers=["Content-Disposition", "X-Conduct-Export-Capped", "X-Conduct-Export-Rows"],
)

# Outermost: gateway-only hostname serves an allowlisted route set (default off).
_gateway_route_mode = parse_gateway_route_mode(os.environ.get(GATEWAY_ROUTE_ENV_MODE))
if _gateway_route_mode != "off":
    app.add_middleware(GatewayRouteAllowlistMiddleware, mode=_gateway_route_mode)

# Per-minute HTTP counters for gatekeeper detectors (fails open).
from app.middleware.request_metrics import RequestMetricsMiddleware
app.add_middleware(RequestMetricsMiddleware)

# Outermost: probe-burst 4xx limiter (fails open; see docs/reference/security-baseline.md).
from app.middleware.probe_burst import ProbeBurstLimiterMiddleware
app.add_middleware(ProbeBurstLimiterMiddleware)

# Outermost: HSTS + nosniff outside local, on every response including 429s.
from app.middleware.security_headers import SecurityHeadersMiddleware
app.add_middleware(SecurityHeadersMiddleware)

from app.core.input_errors import value_error_handler as _value_error_handler
app.add_exception_handler(ValueError, _value_error_handler)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    import uuid
    error_id = str(uuid.uuid4())[:8]
    log.error("unhandled_exception", error_id=error_id, exc_info=exc)
    origin = request.headers.get("origin", "")
    headers = {"Access-Control-Allow-Origin": origin} if origin in _origins else {}
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal error occurred.", "error_id": error_id},
        headers=headers,
    )

app.include_router(organizations_router)
app.include_router(workspaces_router)
app.include_router(workspace_llm_primitives_router)
app.include_router(gateway_profiles_router)
app.include_router(gateway_profiles_v2_router)
app.include_router(report_layouts_router)
app.include_router(workspace_projects_router)
app.include_router(audit_log_router)
app.include_router(workspace_preferences_router)
app.include_router(notifications_router)
app.include_router(projects.router)
from app.modules.auth.console.router import router as console_auth_router
app.include_router(console_auth_router)
app.include_router(playbooks.router)
app.include_router(playbooks_catalog_router)
app.include_router(workflows.router)
app.include_router(workflow_versions.router)
app.include_router(runs.router)
app.include_router(workspace_runs_router)
app.include_router(credentials.router)
app.include_router(env_vars_inventory_router.router)
app.include_router(env_vars_reveal_router.router)
app.include_router(env_vars_router.router)
app.include_router(environments.router)
app.include_router(email_templates.router)
app.include_router(webhooks.router)
app.include_router(eval_router)
app.include_router(insights_router)
app.include_router(guard_config.router)
app.include_router(guard_config.join_router)
app.include_router(guard_members.router)
app.include_router(guard_policies.router)
app.include_router(guard_events.router)
app.include_router(guard_audit_retention.router)
app.include_router(guard_durable_audit.router)
app.include_router(guard_spend.router)
app.include_router(guard_savings.router)
app.include_router(guard_rate_limits.router)
app.include_router(guard_developer_tools.router)
app.include_router(guard_token_guardrails.router)
app.include_router(guard_notifications.router)
app.include_router(guard_alerts.router)
app.include_router(guard_trial.router)
app.include_router(entitlements_router.router)
app.include_router(guard_inbox.router)
app.include_router(guard_approvals_requester.router)
app.include_router(guard_approvals.router)
app.include_router(guard_fixture_approvals.router)
app.include_router(guard_blocks.router)
app.include_router(guard_session_reports.router)
app.include_router(guard_mcp.router)
app.include_router(guard_mcp.well_known_router)
app.include_router(guard_audit_keys.well_known_router)
app.include_router(guard_proxy.router)
app.include_router(guard_proxy.guard_router)
app.include_router(gateway_proxy.router)
app.include_router(guard_ws.router)
app.include_router(guard_signing_key.router)
app.include_router(guard_sessions.router)
app.include_router(guard_discovery.router)
app.include_router(guard_verify.router)
app.include_router(guard_adoption_metrics.router)
app.include_router(guard_knowledge_search.router)
app.include_router(glens_chat.router)
app.include_router(glens_sessions.router)
app.include_router(glens_session_stream.router)
app.include_router(glens_feedback.router)
app.include_router(glens_opener.router)
app.include_router(glens_policy.router)
app.include_router(glens_config.router)
app.include_router(glens_actor_routes.router)
app.include_router(glens_lens_sessions.router)
app.include_router(mcp_http.router)
app.include_router(mcp_http.well_known_router)
app.include_router(telemetry_routes.router)
app.include_router(rbac_router)
app.include_router(me_rbac_router)
app.include_router(mcp_router)
app.include_router(mcp_servers_router)
app.include_router(generate_router)
app.include_router(compliance_router)
app.include_router(cedar_import_router)
app.include_router(okta_sync_router)
app.include_router(federation_router)
app.include_router(federation_delegation_router)
app.include_router(federation_management_router)
app.include_router(whoami_router)
app.include_router(governance_router)
app.include_router(contracts_router)
app.include_router(sdd_router)
app.include_router(session_reports_router)
app.include_router(team_memory_router)
app.include_router(meta_router)
app.include_router(share_router)
app.include_router(agent_identity_router)
app.include_router(cli_auth_router)
app.include_router(oauth_router)
app.include_router(oauth_well_known_router)
app.include_router(oauth_legacy_token_router)
app.include_router(team_os_router)


@app.on_event("startup")
def _startup() -> None:
    from app.core.auth_deployment import validate_api_auth
    validate_api_auth(settings)
    if settings.auth_mode == "proxy":
        from app.modules.auth.oauth.deployment import issuer_url, web_url
        issuer_url()
        web_url()

    import threading
    from app.routers.eval import _cached_report

    def _warm() -> None:
        try:
            _cached_report()
            log.info("eval.cache_warmed")
        except Exception as exc:
            log.warning("eval.cache_warm_failed", error=str(exc))

    def _seed() -> None:
        try:
            from scripts.seed_skill_packs import run as seed_skill_packs
            seed_skill_packs(dry_run=False)
            log.info("guard.skill_packs_seeded")
        except Exception as exc:
            log.error("guard.skill_packs_seed_failed", error=str(exc), exc_info=exc)

    from app.runtime.gateway_transports import preload_if_enabled
    preload_if_enabled()

    threading.Thread(target=_warm, daemon=True, name="eval-cache-warmer").start()
    threading.Thread(target=_seed, daemon=True, name="skill-pack-seeder").start()

    # PR 1 of #2056/#2058 — admission control. No-op unless ADMISSION_ENABLED=true.
    try:
        from app.core.admission import start_background_tasks
        start_background_tasks()
    except Exception as exc:
        log.warning("admission.startup_failed", error=str(exc))

    # PR 6c of #2056 — effective-policy cache. Attaches to invalidation bus.
    # No-op unless EFFECTIVE_POLICY_CACHE_ENABLED=true.
    try:
        from app.core.effective_policy_cache import init_effective_policy_cache
        init_effective_policy_cache()
    except Exception as exc:
        log.warning("effective_policy_cache.startup_failed", error=str(exc))

    # R2 (reviewer P1) — budget-ledger reconciler on startup. No-op
    # unless BUDGET_LEDGER_ENABLED=true. Thread-run so it does not
    # delay the readiness signal; a slow DB does not block traffic.
    def _reconcile_budget() -> None:
        try:
            from app.core.budget_reconciler import run_startup_reconciliation
            result = run_startup_reconciliation()
            log.info(
                "guard.budget.reconcile_startup_result",
                scopes_reconciled=result.get("scopes_reconciled", 0),
                errors=result.get("errors", 0),
                skipped=result.get("skipped", False),
            )
        except Exception as exc:
            log.warning("guard.budget.reconcile_startup_failed", error=str(exc))

    threading.Thread(target=_reconcile_budget, daemon=True, name="budget-reconciler-startup").start()

    # #2229 — Tier 2 deletion completion gate. On boot, count
    # audit-only requests over every supported reporting window. If any
    # workspace has > 0, post one platform-operator Slack alert.
    # Zero across every workspace in staging AND production =>
    # ``NOT EXISTS`` audit-fallback branches in
    # ``AccountingReader.spend_micros_by_workspace`` and
    # ``BudgetLedger.reconcile`` are safe to delete.
    def _audit_fallback_gate() -> None:
        try:
            from app.core.database import SessionLocal
            from app.runtime.accounting.audit_fallback_gate import (
                run_startup_gate,
            )
            r = run_startup_gate(SessionLocal)
            log.info(
                "accounting.audit_fallback_gate_result",
                workspaces_with_audit_only=r["workspaces_with_audit_only"],
                total_audit_only_rows=r["total_audit_only_rows"],
                slack_alert_sent=r["slack_alert_sent"],
                errors=r["errors"],
                ready_for_removal=r["ready_for_removal"],
            )
        except Exception as exc:  # noqa: BLE001
            log.critical(
                "accounting.audit_fallback_gate_startup_failed", error_type=type(exc).__name__
            )

    threading.Thread(
        target=_audit_fallback_gate,
        daemon=True,
        name="accounting-audit-fallback-gate",
    ).start()

    def _budget_recovery_loop() -> None:
        import time
        import os
        interval = int(os.environ.get("BUDGET_LEDGER_RECOVERY_INTERVAL_SEC", "300"))
        while True:
            try:
                from app.core.budget_reconciler import run_recovery_sweep
                r = run_recovery_sweep()
                if not r.get("skipped"):
                    log.info(
                        "guard.budget.recovery_sweep_tick",
                        committed=r.get("committed", 0),
                        released=r.get("released", 0),
                        left_open=r.get("left_open", 0),
                        errors=r.get("errors", 0),
                    )
            except Exception as exc:
                log.warning("guard.budget.recovery_sweep_failed", error=str(exc))
            time.sleep(max(60, interval))

    threading.Thread(
        target=_budget_recovery_loop,
        daemon=True,
        name="budget-recovery-worker",
    ).start()


@app.on_event("startup")
async def _startup_async() -> None:
    # PR 6e of #2056 — invalidation bus. bus.start() spawns the Redis
    # pub/sub subscriber loop; without it, subscribers registered by
    # AuthCache / EffectivePolicyCache never fire and cross-worker
    # invalidations never arrive (caches only recover on TTL).
    # No-op unless INVALIDATION_BUS_ENABLED=true.
    try:
        from app.core.invalidation_bus import get_bus
        await get_bus().start()
    except Exception as exc:
        log.warning("invalidation_bus.startup_failed", error=str(exc))

    # PR 6b of #2056 — auth cache singleton. Attaches to invalidation
    # bus (subscribes to auth.* kinds) via the AuthCache constructor.
    # No-op behavior unless AUTH_CACHE_ENABLED=true; the singleton is
    # still created so bus subscribers are always ready to receive
    # invalidations (harmless when the read path bypasses the cache).
    try:
        from app.core.auth_cache import init_auth_cache
        from app.core.invalidation_bus import get_bus
        from app.modules.guard.gateway_helpers import auth_cache_fetch_member
        init_auth_cache(
            fetch=auth_cache_fetch_member,
            invalidation_bus=get_bus(),
        )
    except Exception as exc:
        log.warning("auth_cache.startup_failed", error=str(exc))


@app.on_event("shutdown")
async def _shutdown_gateway_transports() -> None:
    """X5 — close the worker-lifetime httpx clients held by the
    v2 gateway transports on graceful shutdown so the connection pool
    releases cleanly. Idempotent: safe if the coordinator was never
    lazily initialised (workers that only served v1 traffic)."""
    try:
        from app.runtime.gateway_transports import shutdown as _v2_transports_shutdown
        await _v2_transports_shutdown()
        log.info("gateway.v2.transports.shutdown_complete")
    except Exception as exc:
        log.warning("gateway.v2.transports.shutdown_failed", error=str(exc))


@app.get("/health")
def health():
    """Legacy alias for /live. render.yaml points healthCheckPath at /health;
    kept for backward compat with existing deploys."""
    return {"status": "ok"}


@app.get("/live")
def live():
    """Liveness — is this process running? Cheap, never touches DB/Redis.
    Matches k8s liveness-probe semantics: return 200 if the event loop is
    responsive, nothing else."""
    return {"status": "ok"}


@app.get("/health/stream")
async def stream_health():
    """Streaming health (#2685): a short SSE response that exercises the
    ingress -> app streaming path end to end. No provider call, no charge,
    no DB. /live and /ready say the process is up; this says chunked
    streams survive the proxy chain. Terminal frame mirrors Responses
    semantics so a probe can assert a clean terminal event."""
    import asyncio as _asyncio
    from fastapi.responses import StreamingResponse as _SR
    from app.modules.guard import gateway_stream_constants as _C

    async def _frames():
        for i in range(_C.HEALTH_PROBE_FRAMES):
            yield f'event: probe.chunk\ndata: {{"type":"probe.chunk","seq":{i}}}\n\n'.encode()
            await _asyncio.sleep(_C.HEALTH_PROBE_INTERVAL_SECONDS)
        yield b'event: response.completed\ndata: {"type":"response.completed","probe":true}\n\n'

    return _SR(_frames(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/ready")
def ready(response: Response):
    """Readiness — can this process serve traffic? Checks DB, Redis, and
    schema head. Returns 503 if any dependency is unavailable so a load
    balancer removes the pod until it recovers (audit O01).
    """
    from sqlalchemy import text as _t
    from app.core.database import SessionLocal as _SL

    checks: dict[str, str] = {}
    ok = True

    # DB — SELECT 1 with a short timeout. Also confirms Alembic head is
    # readable, which is enough of a "schema present" signal without
    # bolting on version comparisons.
    db = _SL()
    try:
        db.execute(_t("SELECT 1"))
        db.execute(_t("SELECT version_num FROM alembic_version LIMIT 1"))
        checks["db"] = "ok"
    except Exception as _exc:
        checks["db"] = "unavailable"
        ok = False
        log.warning("ready.db_check_failed", err=str(_exc))
    finally:
        db.close()

    # Redis — PING. Callers hit it for rate limits, queue, and challenge
    # storage; skipping this would let a broken Redis serve 200s.
    try:
        import redis as _redis
        r = _redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)
        r.ping()
        checks["redis"] = "ok"
    except Exception as _exc:
        checks["redis"] = "unavailable"
        ok = False
        log.warning("ready.redis_check_failed", err=str(_exc))

    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "not_ready", "checks": checks}


@app.get("/health/sandbox")
def sandbox_health():
    """Diagnose which execution backend is active.
    Modal is workspace-scoped — platform-level Modal config is intentionally removed (#202).
    """
    return {
        "modal_backend": "workspace-scoped",
        "note": "Modal credentials must be set in Settings → Environments (MODAL_TOKEN_ID / MODAL_TOKEN_SECRET). No platform-level fallback.",
        "active_backend": "modal (subprocess-isolated) or local",
    }
