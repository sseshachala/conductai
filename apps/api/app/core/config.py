from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings

import os as _os

from app.core.auth_deployment import LOCAL_ENVIRONMENTS, AuthMode, validate_auth_mode
from app.modules.gatekeeper import phase2_constants as _gk2


def normalize_database_url(url: str) -> str:
    """Pin bare Postgres URLs to psycopg2.

    SQLAlchemy 2.1 maps a bare ``postgresql://`` to psycopg (v3), which we
    don't install — every engine must go through this.
    """
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    if url.startswith("postgresql://") and "+psycopg2" not in url:
        url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


class Settings(BaseSettings):
    database_url: str = "postgresql://marshal:marshal@postgres:5432/marshal"

    @property
    def sqlalchemy_database_url(self) -> str:
        return normalize_database_url(self.database_url)
    redis_url: str = "redis://redis:6379"
    anthropic_api_key: str = ""
    encryption_key: str = "dev-only-32-byte-key-change-this!"
    debug: bool = False
    # Gateway streaming reliability (#2685). Total timeout is the published
    # profile's timeout_seconds; these bound silence inside a stream.
    gateway_stream_first_byte_timeout_seconds: float = 120.0
    gateway_stream_idle_timeout_seconds: float = 300.0
    # Base URL for callbacks (approval webhooks, etc.)
    api_base_url: str = "http://localhost:8000"
    # Frontend URL — used for trace links in Slack/email notifications
    app_url: str = "https://conductai.ai"
    # Slack signing secret for verifying interactive component payloads
    slack_signing_secret: str = ""
    # Deployment choice; missing credentials never select development access.
    auth_mode: AuthMode = "clerk"
    console_oidc_issuer: str = ""
    console_oidc_client_id: str = ""
    console_oidc_jwks_url: str = ""
    console_oidc_ca_file: str | None = None
    console_proxy_secret: str = ""
    clerk_secret_key: str = ""
    clerk_frontend_api: str = ""  # e.g. "clerk.your-domain.com"
    clerk_audience: str = ""      # set to the expected aud claim to enable audience verification
    # Email — system-level default; can also be added per-workspace in Settings
    resend_api_key: str = ""
    email_from: str = "Conduct AI <notifications@conductai.ai>"
    # Comma-separated addresses emailed on each new signup; empty disables it.
    signup_notify_emails: str = ""
    # Webhook secrets
    clerk_webhook_secret: str = ""   # Clerk signing secret (whsec_…) for user.created events
    vercel_webhook_secret: str = ""
    github_webhook_secret: str = ""
    # CORS — comma-separated allowed origins.
    # Empty string = no CORS (blocks all cross-origin). Must be explicitly set.
    # Example: ALLOWED_ORIGINS=https://conductai.ai,https://app.conductai.ai
    allowed_origins: str = ""

    # When true, GET /guard/spend/budget-check rejects calls without a valid
    # agent/member token (401). Default off so older CLIs keep working.
    budget_check_require_auth: bool = False

    # Environment — used to gate dev-only defaults (e.g. encryption key check)
    environment: str = "development"

    # Interactive API docs (/docs, /redoc, /openapi.json). None = served only in a local environment;
    # hosted services hide them unless an operator sets API_DOCS_ENABLED=true (e.g. a private self-hosted API).
    api_docs_enabled: bool | None = None

    @property
    def api_docs_public(self) -> bool:
        return self.is_local_environment if self.api_docs_enabled is None else self.api_docs_enabled

    @property
    def is_local_environment(self) -> bool:
        """True only for an explicit local/development value.

        Security gates must use this (not ``environment == "production"``) so
        an unset, misspelled or new value (``prod``, ``staging``) fails closed.
        """
        return self.environment.strip().lower() in LOCAL_ENVIRONMENTS

    # Hostnames/IPs for which outbound-URL validation (app.core.egress) skips
    # the public-address check. For self-hosted installs that legitimately
    # target internal services. Empty by default.
    # Env: EGRESS_ALLOWED_HOSTS='["llm.corp.internal"]'
    egress_allowed_hosts: list[str] = []

    # Logging
    log_level: str = "INFO"

    # Admin — used to approve waitlisted users via POST /projects/admin/approve
    admin_secret: str = ""

    # Modal sandbox — DEPRECATED: runtime now uses workspace BYO credentials (MODAL_TOKEN_ID
        # Embeddings — set one provider key to enable the memory block
    openai_api_key: str = ""   # text-embedding-3-small (1536d)
    voyage_api_key: str = ""   # voyage-3-lite (512d) — future

    # Pricing registry overrides (optional).
    # MODEL_PRICING_OVERRIDES_JSON format:
    # {
    #   "version": "2026-06-10",
    #   "providers": {
    #     "anthropic": {"claude-sonnet-4-6": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}},
    #     "openai": {"gpt-4.1-mini": {"input": 0.4, "output": 1.6}}
    #   }
    # }
    pricing_registry_version: str = "2026-06-26-proxy"
    pricing_overrides_json: str = ""

    # Fixture promotion — fallback repo if not derivable from the run's workflow
    github_promotion_repo: str = ""

    # Runtime deterministic execution budgets (phase 2 reliability defaults)
    default_max_cost_usd: float = 5.0

    # Watchdog — tunable thresholds
    # Slack alerts are per-workspace: token from the workspace's Slack integration,
    # channel from workspace.preferences["watchdog_channel"].
    watchdog_stale_minutes: int = 15
    watchdog_approval_timeout_minutes: int = 120
    watchdog_interval_seconds: int = 60

    # Guard proxy — public URL of this server's /proxy endpoint
    conduct_proxy_url: str = "https://gateway.conductai.ai/gateway/v1"

    # reCAPTCHA v3 — used to verify anonymous playbook submissions
    recaptcha_secret_key: str = ""
    recaptcha_min_score: float = 0.5

    # Sentry — leave blank to disable
    sentry_dsn: str = ""
    app_version: str = "1.0.0"

    # Platform operators — Clerk user IDs that can access cross-tenant ops
    # endpoints (e.g. /guard/trial/ops). Comma-separated. Empty = nobody,
    # which is the correct default; grant explicitly to on-call staff only.
    # A tenant admin role must NEVER be enough on its own — see audit S05.
    platform_operator_clerk_ids: str = ""

    # Trusted ingress proxies — comma-separated CIDR list of load balancers
    # whose X-Forwarded-For headers we trust (e.g. "10.0.0.0/8" for Render's
    # internal LB). If unset, X-Forwarded-For is ignored and request.client.host
    # is used. Never trust the *first* XFF value blindly — audit S12.
    trusted_proxy_cidrs: str = ""
    # Cloudflare edge ranges (https://www.cloudflare.com/ips-v4 and /ips-v6, comma
    # separated). Optional hardening for CF-Connecting-IP: when set, that header is
    # honoured only if the hop that reached our proxy is a Cloudflare address, so a
    # caller hitting the origin directly cannot forge it. Requires trusted_proxy_cidrs.
    cloudflare_proxy_cidrs: str = ""

    # Hook journal authentication rollout. Deploy API support and the updated
    # CLI first, then set true after clients have upgraded.
    guard_require_hook_auth: bool = False

    # Phase 1 of #1959 — durable inference audit. Off by default; when set
    # true, the accepted-then-finalized writer becomes the canonical write
    # path. Phase 1 lands the writer functions and schema so callers can
    # opt in incrementally; Phase 2 routes _proxy() through them. Keep off
    # in prod until Phase 5's contract-test gate signs off.
    guard_use_durable_audit: bool = False

    # #2001 — Gateway Profile v2 rollout switch. When true, the resolver
    # reads the immutable ``gateway_profile_bindings`` table by
    # (workspace, environment, model_alias) and pins the revision through
    # every attempt. When false, the legacy resolver walks the mutable
    # ``gateway_profiles.config`` column. Off by default; flipping it on
    # for a workspace requires an admin to publish at least one v2 profile
    # before any v2 routing kicks in, otherwise the resolver returns None
    # and the existing fail-closed path fires — safe by design.
    guard_gateway_profile_v2: bool = False

    # ── PR 3 canary rollout for Gateway Profile v2 ────────────────────
    # Same shape as ``guard_durable_audit_*`` (#1995) — deterministic
    # per-workspace bucketing on top of the global flag so we can ramp
    # traffic without a code deploy. Precedence at read time:
    #   1. Global ``guard_gateway_profile_v2`` off = feature off everywhere.
    #   2. Global on + workspace in allowlist = on regardless of pct.
    #   3. Global on + pct bucket hit = on.
    # Same workspace always lands in the same bucket for a given pct, so
    # a customer's traffic never oscillates between v1 and v2 mid-session.
    guard_gateway_profile_v2_rollout_pct: int = 0
    # Comma-separated workspace UUIDs. Kept as a plain string so env-var
    # parsing stays simple (pydantic-settings list[str] wants JSON on the
    # env side, which is annoying to set in Render). Wins over pct so a
    # workspace can be dark-launched even at pct=0.
    guard_gateway_profile_v2_allowlist: str = ""

    # #2159 — Tools / function calling on /gateway/v1/completions.
    # PR 1 (this) lands the shim wire-in behind this flag; PR 2 adds
    # the response gate + audit fields. Default OFF so today's
    # ``extra="forbid"`` rejection of ``tools`` is preserved in prod
    # until PR 2 is in — accepting ``tools`` without the response gate
    # would let unscanned tool_call arguments flow back to callers.
    # Flip on per-workspace via env var after PR 2 lands.
    guard_gateway_tools_enabled: bool = False


    # #2331 durable knowledge projection outbox. Disabled by default for a
    # schema-first rollout; pause is an independent emergency stop that leaves
    # audit ingestion and enforcement untouched.
    guard_projection_queue_enabled: bool = False
    guard_projection_paused: bool = False
    guard_projection_retention_days: int = Field(default=30, gt=0, le=3650)
    # Retention cleanup is an independent worker daemon. Keep destructive
    # cleanup disabled and dry-run enabled until operators have inspected the
    # aggregate candidate metrics/logs for their deployment.
    guard_projection_retention_cleanup_enabled: bool = False
    guard_projection_retention_dry_run: bool = True
    guard_projection_retention_interval_seconds: int = Field(
        default=3600, ge=60, le=86400
    )
    guard_projection_allowed_summary_window_minutes: int = Field(default=60, gt=0, le=1440)
    guard_projection_queue_max_depth: int = Field(default=10_000, gt=0)
    guard_projection_consumer_concurrency: int = Field(default=1, ge=0, le=64)
    guard_projection_lease_seconds: int = Field(default=300, gt=0)
    guard_projection_max_attempts: int = Field(default=5, gt=0, le=100)
    guard_projection_retry_base_seconds: int = Field(default=5, gt=0)
    guard_projection_retry_max_seconds: int = Field(default=900, gt=0)
    guard_projection_reconciliation_interval_seconds: int = Field(default=60, gt=0)
    guard_projection_reconciliation_batch_size: int = Field(default=100, gt=0, le=5000)
    # Request/reconciliation Redis calls must never hold an audit response open
    # indefinitely. Blocking worker consumers intentionally omit socket_timeout
    # because BLMOVE has its own finite server-side timeout.
    guard_projection_redis_connect_timeout_seconds: float = Field(
        default=0.25, gt=0, le=5
    )
    guard_projection_redis_socket_timeout_seconds: float = Field(
        default=0.5, gt=0, le=10
    )
    # Maximum time an enqueued pending/retry intent may remain unclaimed before
    # reconciliation reserves and redispatches it. When unset, projection_queue
    # derives a conservative value from the lease and reconciliation interval.
    guard_projection_delivery_timeout_seconds: int | None = Field(default=None, gt=0)
    # DEPRECATED compatibility setting retained for existing deployments.
    # New retention behavior is driven by per-row retention metadata and
    # guard_projection_retention_days; do not remove until old env/config
    # inventories have been migrated.
    guard_projection_prune_after_days: int = Field(default=7, gt=0, le=3650)
    guard_projection_prune_batch_size: int = Field(default=500, gt=0, le=5000)

    # Raw payload retention is independent of search retention. No compliance
    # period is assumed; operators must configure storage and inspect dry-run.
    guard_audit_retention_enabled: bool = False
    guard_audit_retention_dry_run: bool = True
    guard_audit_retention_days: int | None = Field(default=None, gt=0, le=36500)
    guard_audit_retention_interval_seconds: int = Field(default=3600, ge=60, le=86400)
    guard_audit_retention_batch_size: int = Field(default=100, gt=0, le=1000)

    # Signed audit chain-head checkpoints (#2524 item 2). "off" (default) disables
    # the worker job; "kms" signs with an AWS KMS asymmetric sign-only key;
    # "local" signs with an Ed25519 private key held in settings (on-prem/dev).
    guard_audit_checkpoint_backend: Literal["off", "kms", "local"] = "off"
    guard_audit_checkpoint_kms_key_id: str | None = None
    guard_audit_checkpoint_kms_region: str | None = None
    guard_audit_checkpoint_ed25519_private_key: SecretStr | None = None  # base64 32-byte seed or PEM
    guard_audit_checkpoint_interval_seconds: int = Field(default=3600, ge=60, le=86400)
    guard_audit_checkpoint_retention_days: int = Field(default=365, ge=30, le=36500)
    guard_audit_archive_endpoint: str | None = None
    guard_audit_archive_bucket: str = ""
    guard_audit_archive_region: str = "us-east-1"
    guard_audit_archive_prefix: str = "conduct/audit"
    guard_audit_archive_access_key_id: SecretStr | None = None
    guard_audit_archive_secret_access_key: SecretStr | None = None
    guard_audit_archive_session_token: SecretStr | None = None
    guard_audit_archive_signing_key: SecretStr | None = None
    guard_audit_archive_encryption_key: SecretStr | None = None
    guard_audit_archive_ca_bundle: str | None = None
    guard_audit_archive_path_style: bool = False
    guard_audit_archive_timeout_seconds: int = Field(default=10, gt=0, le=60)
    guard_audit_archive_max_bytes: int = Field(default=16_777_216, ge=1024, le=67_108_864)

    # #2155 — Streaming + tools with buffered-delta validation. When on,
    # ``stream=true`` combined with ``tools`` is accepted; the streaming
    # response is wrapped so each tool_call's ``arguments`` fragments
    # are buffered across SSE deltas, run through the response-gate
    # validator + redactor once assembled, and emitted only if
    # validation passes. On failure, a synthetic SSE error frame
    # replaces the tool_call — no raw unsafe bytes reach the client.
    # #2686: default ON so streamed tool calls are checked like
    # non-streamed ones; set GUARD_GATEWAY_TOOLS_STREAM_ENABLED=false to
    # restore the shim's 400 rejection and pass-through on native routes.
    guard_gateway_tools_stream_enabled: bool = True

    # #2170 PR 3 — brain_block sends stream=true through the canonical
    # /completions shim when this is set (uses SSE reassembly on the
    # adapter side to reconstruct tool_calls). Depends on
    # ``guard_gateway_tools_stream_enabled`` being on at the gateway too
    # — the shim rejects stream+tools without it. Default OFF so the
    # non-streaming path stays live until ops flips both flags.
    guard_brain_streaming_enabled: bool = False

    # #2166 — Vision (image_url content parts). When on, the shim
    # accepts multimodal messages with image_url parts (``https://``
    # and ``data:image/*`` URLs only), enforces per-message image
    # count + per-URL size caps, and hands text parts to the existing
    # redaction path. Anthropic-target conversion + per-image token
    # estimation shipped in PR 2 — default now ON. Ops can flip OFF
    # per-env if a workspace hits provider-side vision limits before
    # our own caps do (should be rare — ours are strictly tighter).
    guard_gateway_vision_enabled: bool = True

    # #2209 PR 3 (Flight Recorder cross-links) — canonical base URL for
    # the Flight Recorder UI. When set, AccountingReader includes
    # deep-links on receipts + aggregates so Lens can hyperlink answers
    # ("this attempt cost $X — see the full request trace"). Blank
    # disables link generation; consumers render request_ids as plain
    # text until #2069 publishes its route + subscribes to this contract.
    #
    # Contract (owned by #2209, subscribed by #2069):
    #   {base}/requests/{request_id}
    #   {base}/requests/{request_id}/attempts/{attempt_ordinal}
    # Flight Recorder MUST resolve those to the request / attempt
    # detail pages. No trailing slash on the base.
    flight_recorder_base_url: str = ""

    # #2001 commit 4 — LiteLLM in-process transport switch. When true,
    # v2 profiles whose targets carry transport=litellm_sdk execute
    # through the embedded LiteLLM SDK (anthropic_messages,
    # responses, chat_completions, token_counter). When
    # false, transport=litellm_sdk targets fall through to the
    # legacy RawHTTPTransport passthrough — safe rollback for the flag.
    # Independent from guard_gateway_profile_v2: a workspace can
    # publish a v2 profile before the in-process transport is enabled,
    # and the transport can be enabled globally before any v2 profile
    # exists.
    guard_litellm_in_process: bool = False

    # Seconds after which a still-'accepted' guard_audit_events row is
    # considered orphaned by the Phase 4 reconciler. 630s = 10 min upstream
    # request timeout + 30s buffer, so a legitimate long request (deep-
    # research, high-token completion) is never orphaned mid-flight. The
    # streaming path also renews this lease every 30s while chunks flow.
    # Post-P1-review: original 60s default caused premature orphaning of
    # slow legitimate calls; the streaming heartbeat + this larger buffer
    # closes the observed data-loss window.
    guard_durable_audit_lease_seconds: int = 630

    # How often the streaming _wrap in guard/router.py renews an in-flight
    # row's lease. Must be strictly less than the lease so a stream stall
    # gets picked up by the reconciler within one poll interval. Actor-
    # heartbeat pattern (Kubernetes leases, Consul sessions, etcd).
    guard_durable_audit_stream_renew_seconds: int = 30

    # When true, an insert_accepted() failure returns HTTP 503 rather than
    # silently falling back to single-phase record() and forwarding
    # upstream. Contract: 'persist before forwarding'. Set false ONLY in
    # local dev where a broken DB shouldn't block iteration; production
    # must always be fail-closed. Post-P1-review finding 1.
    guard_durable_audit_fail_closed: bool = True

    # ── Phase 5 canary rollout (#1995) ────────────────────────────────
    # Two knobs on top of guard_use_durable_audit that let us ramp
    # traffic on prod without a code deploy. Deterministic per-workspace
    # bucketing means the SAME workspace always lands in the same slot
    # of a given percentage — no flapping mid-session between the two
    # writer paths.
    #
    # Rollout: allowlist first (internal test WS), then bump pct 0 → 1
    # → 10 → 25 → 50 → 100, watching guard_audit_failed_total between
    # each step. Rollback = drop pct to 0; workspaces fall back to the
    # legacy single-phase writer immediately, no deploy needed.
    guard_durable_audit_rollout_pct: int = 0
    # Comma-separated workspace UUIDs. Kept as a plain string so env-var
    # parsing stays simple (pydantic-settings list[str] wants JSON on the
    # env side, which is annoying to set in Render). Split at read time
    # via ``durable_audit_allowlist_ids`` below.
    guard_durable_audit_allowlist: str = ""



    # Phase 4 of #1959 — reconciler poll interval. Runs every 120s by
    # default (2× the lease), so an orphan surfaces within one interval
    # of its lease expiring. Set to 0 to disable the daemon; useful in
    # local dev or when the trial worker is the only workload.
    guard_durable_audit_reconciler_seconds: int = 120

    # #2682 - read the adoption metrics from the daily rollup tables instead of raw events.
    # On since parity was verified on 2026-12-19; a workspace whose rollup is behind still answers from raw events.
    # Set GUARD_ADOPTION_ROLLUP_ENABLED=false to force the raw path (see docs/reference/adoption-metrics.md).
    guard_adoption_rollup_enabled: bool = True

    # #1996 — Slack alerter for durable-audit failures. Watches the
    # GUARD_AUDIT_FAILED counter and posts to Conduct's internal ops
    # Slack channel when a per-reason delta crosses threshold. Setting
    # seconds = 0 disables the loop.
    guard_durable_audit_alerter_seconds: int = 60
    guard_durable_audit_alerter_cooldown_seconds: int = 900  # 15 min per reason

    # Probe-burst limiter (app/middleware/probe_burst.py): per-client 4xx counter.
    # Fails open on Redis outage. Docs: docs/reference/security-baseline.md.
    # Gatekeeper: platform detectors over our own production (worker) and the
    # per-minute HTTP counters they read (API middleware).
    gatekeeper_enabled: bool = True
    gatekeeper_interval_seconds: int = 300
    gatekeeper_dedupe_seconds: int = 3600
    gatekeeper_containment_enabled: bool = True     # auto-pause trials / block domains on critical signup abuse
    gatekeeper_containment_pause_seconds: int = 86400
    gatekeeper_alert_emails: str = "hello@conductai.ai"  # comma-separated; empty disables email
    gatekeeper_email_min_severity: str = "critical"
    gatekeeper_email_min_interval_seconds: int = 900
    gatekeeper_incident_quiet_seconds: int = 7200   # Slack thread stays open this long after the last alert
    gatekeeper_trial_many_ips: int = 20             # distinct client IPs per young workspace per hour
    # Gatekeeper Phase 3 (adaptive baselines, rules/anomaly.py): robust-z
    # thresholds over hour-of-week baselines; see baseline_constants.py.
    gatekeeper_anomaly_score_threshold: float = 4.0
    gatekeeper_anomaly_critical_score: float = 10.0
    gatekeeper_anomaly_drop_fraction: float = 0.1
    # Gatekeeper Phase 2 (auth.* rules): thresholds; defaults in modules/gatekeeper/phase2_constants.py.
    gatekeeper_auth_failed_5m: int = _gk2.FAILED_AUTH_5M_THRESHOLD
    gatekeeper_auth_failed_15m: int = _gk2.FAILED_AUTH_15M_THRESHOLD
    gatekeeper_auth_failed_route_15m: int = _gk2.FAILED_AUTH_ROUTE_15M_THRESHOLD
    gatekeeper_auth_webhook_failures_15m: int = _gk2.WEBHOOK_FAILURES_15M_THRESHOLD
    gatekeeper_auth_trial_probe_15m: int = _gk2.TRIAL_PROBE_15M_THRESHOLD
    gatekeeper_auth_denials_15m: int = _gk2.DENIALS_15M_THRESHOLD
    gatekeeper_auth_new_credentials_per_ws: int = _gk2.NEW_CREDENTIALS_PER_WS_THRESHOLD
    gatekeeper_auth_external_invites_per_ws: int = _gk2.EXTERNAL_INVITES_PER_WS_THRESHOLD
    # Gatekeeper Phase 1 thresholds (defaults in modules/gatekeeper/phase1_constants.py).
    gatekeeper_signup_spike_warn: int = 10           # new workspaces per hour
    gatekeeper_signup_spike_critical: int = 25
    gatekeeper_signup_burst_min: int = 5             # new workspaces per 10 min
    gatekeeper_signup_domain_repeat: int = 4         # same email domain per hour
    gatekeeper_signup_name_repeat: int = 4           # same workspace name per hour
    gatekeeper_signup_blocked_critical: int = 10     # blocked trial attempts per hour
    gatekeeper_usage_requests_per_hour: int = 2000   # per workspace or agent identity
    gatekeeper_usage_spend_per_hour_usd: float = 20.0
    gatekeeper_usage_new_workspace_requests: int = 500
    gatekeeper_usage_trial_limit_hits: int = 20      # limit refusals per trial workspace per hour
    gatekeeper_errors_5xx_warn: int = 10             # per 15 min
    gatekeeper_errors_5xx_critical: int = 50
    gatekeeper_errors_422_surge: int = 100           # per 15 min
    # Anonymous CLI trial (/guard/trial/provision + /redeem) abuse controls.
    guard_trial_enabled: bool = True            # false = pause trial signups (503)
    guard_trial_blocked_email_domains: str = ""  # comma-separated, adds to the built-in disposable list
    guard_trial_global_cap: int = 200            # anonymous provisions per hour, all callers
    # Cloudflare Turnstile secret for the trial human check (/guard/trial/verify-human).
    # Unset outside local = trial redeem refuses every challenge (fail closed).
    turnstile_secret_key: str = ""
    # Hostnames a Turnstile token may come from (Cloudflare reports where it was
    # solved). Blocks tokens farmed on another site. Empty = skip the check.
    turnstile_allowed_hostnames: str = "conductai.ai,www.conductai.ai,app.conductai.ai"
    probe_limiter_enabled: bool = True
    # Per-IP hourly caps on anonymous endpoints (app/core/anon_limit.py).
    anon_limit_enabled: bool = True
    probe_limiter_threshold: int = 60          # counted 4xx per window
    probe_limiter_window_seconds: int = 300
    probe_limiter_cooldown_seconds: int = 900  # 429 period once tripped
    probe_limiter_alert_cooldown_seconds: int = 900  # one Slack alert per client
    # Without TRUSTED_PROXY_CIDRS: key on the Nth X-Forwarded-For hop from the right,
    # appended by a platform proxy that keeps client-sent entries (Render behind Cloudflare: 2). 0 = skip.
    probe_limiter_xff_hops: int = 0

    # ── Platform-operator Slack (Conduct's own ops channel) ───────────
    # Distinct from any customer workspace's Slack integration. Used by
    # every internal alerter (durable audit, and eventually fail-open +
    # trial-spend once they're migrated off the legacy webhook path).
    # Missing either value = platform alerters run in log-only mode
    # (safe default in staging / local).
    #
    # ``slack_bot_token`` is Conduct's own workspace bot token (xoxb-*)
    # with ``chat:write`` scope. ``conduct_internal_alert_slack_channel``
    # is the channel name (``#prod-alerts``) or id (``C0…``).
    slack_bot_token: str = ""
    conduct_internal_alert_slack_channel: str = ""

    # /metrics scrape token — audit O01. Empty in production means /metrics
    # refuses every caller (fail-closed). Empty in local/development leaves
    # the endpoint open so devs can `curl /metrics` without extra setup.
    # Scrapers pass the value in header `X-Metrics-Token`.
    metrics_token: str = ""

    def durable_audit_allowlist_ids(self) -> frozenset[str]:
        """Split the comma-separated allowlist env into a set of ids."""
        if not self.guard_durable_audit_allowlist:
            return frozenset()
        return frozenset(
            part.strip()
            for part in self.guard_durable_audit_allowlist.split(",")
            if part.strip()
        )

    def gateway_profile_v2_allowlist_ids(self) -> frozenset[str]:
        """Split the comma-separated v2 allowlist env into a set of ids."""
        if not self.guard_gateway_profile_v2_allowlist:
            return frozenset()
        return frozenset(
            part.strip()
            for part in self.guard_gateway_profile_v2_allowlist.split(",")
            if part.strip()
        )

    def gateway_profile_v2_enabled_for(self, workspace_id: str) -> bool:
        """Deterministic per-workspace enable check for Gateway Profile v2.

        Precedence:
        1. Global kill switch — ``guard_gateway_profile_v2=False`` disables
           the whole feature regardless of allowlist / pct.
        2. Allowlist — explicit workspace UUIDs always on. Wins over pct
           so a workspace can be dark-launched even at pct=0.
        3. Percentage bucket — SHA-256 the workspace id and compare its
           first 4 bytes mod 100 to the rollout pct. Same workspace
           always lands in the same bucket for a given pct, so a
           workspace never oscillates between v1 and v2 mid-session;
           only bumps to pct move it across the line.

        Mirrors ``durable_audit_enabled_for`` on purpose — the two
        canaries have the same shape so operators can reason about
        them the same way.
        """
        if not self.guard_gateway_profile_v2:
            return False
        if workspace_id in self.gateway_profile_v2_allowlist_ids():
            return True
        pct = self.guard_gateway_profile_v2_rollout_pct
        if pct <= 0:
            return False
        if pct >= 100:
            return True
        import hashlib
        digest = hashlib.sha256(workspace_id.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % 100
        return bucket < pct

    def durable_audit_enabled_for(self, workspace_id: str) -> bool:
        """Deterministic per-workspace enable check for #1995 canary.

        Precedence:
        1. Global kill switch — ``guard_use_durable_audit=False`` disables
           the whole feature regardless of allowlist / pct.
        2. Allowlist — explicit workspace UUIDs always on. Wins over pct
           so a workspace can be dark-launched even at pct=0.
        3. Percentage bucket — SHA-256 the workspace id and compare its
           first 4 bytes mod 100 to the rollout pct. Same workspace
           always lands in the same bucket for a given pct, so a
           workspace never oscillates between the durable and legacy
           writer mid-session; only bumps to pct move it across the
           line.
        """
        if not self.guard_use_durable_audit:
            return False
        if workspace_id in self.durable_audit_allowlist_ids():
            return True
        pct = self.guard_durable_audit_rollout_pct
        if pct <= 0:
            return False
        if pct >= 100:
            return True
        import hashlib
        digest = hashlib.sha256(workspace_id.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % 100
        return bucket < pct

    class Config:
        env_file = ".env"
        extra = "ignore"  # tolerate stray legacy env vars so app boots cleanly


settings = Settings()

# A hosted platform (Render sets RENDER; every k8s pod gets
# KUBERNETES_SERVICE_HOST) must never run with the "development" default —
# that silently disables the encryption-key, sandbox and metrics gates.
# Coerce rather than crash so a service that never set ENVIRONMENT (e.g. a
# worker) keeps running, but with production gates. Escape hatch for a
# deliberate dev deployment: CONDUCT_ALLOW_LOCAL_ENV_ON_PLATFORM=1.
if (
    (_os.environ.get("RENDER") or _os.environ.get("KUBERNETES_SERVICE_HOST"))
    and settings.is_local_environment
    and _os.environ.get("CONDUCT_ALLOW_LOCAL_ENV_ON_PLATFORM") != "1"
):
    import logging as _boot_logging
    _boot_logging.getLogger(__name__).error(
        "SECURITY: ENVIRONMENT=%r on a hosted platform — treating as production. "
        "Set ENVIRONMENT=production explicitly.", settings.environment,
    )
    settings.environment = "production"

validate_auth_mode(settings)

_DEFAULT_ENCRYPTION_KEY = "dev-only-32-byte-key-change-this!"
if not settings.is_local_environment and settings.encryption_key == _DEFAULT_ENCRYPTION_KEY:
    raise RuntimeError(
        "ENCRYPTION_KEY must be set in non-local environments. Refusing to start."
    )


def validate_cors_origins(s: Settings) -> None:
    """Refuse a wildcard CORS origin outside local, whatever the environment is named."""
    if not s.is_local_environment and s.allowed_origins.strip() == "*":
        raise RuntimeError(
            f"CORS allowed_origins is set to '*' in non-local environment {s.environment!r}. "
            "Set ALLOWED_ORIGINS to a comma-separated list of allowed origins "
            "(e.g. 'https://conductai.ai,https://app.conductai.ai')."
        )


validate_cors_origins(settings)

# 1.2 — Warn on missing JWT verification vars in all non-dev environments.
# Not a boot failure: services that never verify Clerk JWTs (worker) share
# this module. CLERK_FRONTEND_API is also the JWKS source (auth._fetch_jwks),
# so when it is unset no Clerk token verifies at all — the issuer check can't
# be bypassed. CLERK_AUDIENCE is optional: Clerk session tokens carry no
# `aud` unless a JWT template adds one.
if not settings.is_local_environment:
    import logging as _logging
    _env_log = _logging.getLogger(__name__)
    if not settings.clerk_frontend_api:
        _env_log.warning("SECURITY: CLERK_FRONTEND_API not set — JWT issuer not verified")
    if not settings.clerk_audience:
        _env_log.warning("SECURITY: CLERK_AUDIENCE not set — JWT audience not verified")
    # Secrets whose absence makes the matching endpoint reject (or, for the
    # captcha, reject anonymous submissions) outside local. Warn so operators
    # see the feature is dark rather than discovering it from user reports.
    for _name, _val in (
        ("CLERK_WEBHOOK_SECRET", settings.clerk_webhook_secret),
        ("GITHUB_WEBHOOK_SECRET", settings.github_webhook_secret),
        ("VERCEL_WEBHOOK_SECRET", settings.vercel_webhook_secret),
        ("RECAPTCHA_SECRET_KEY", settings.recaptcha_secret_key),
        ("TURNSTILE_SECRET_KEY", settings.turnstile_secret_key),
    ):
        if not _val:
            _env_log.warning("SECURITY: %s not set — the endpoint it protects rejects requests", _name)
