# Security baseline

Technical baseline for contributors and reviewers. It states the rules the code
is held to and links the document that holds the detail. Where no detailed
document exists, the gap is named so it can be closed rather than assumed.

| Area | Baseline rule | Detail | Enforced by |
|---|---|---|---|
| Tenant isolation | Every query that returns tenant data is scoped by the caller's workspace or organization, resolved server-side from the authenticated identity, never from a client-supplied id alone. | `apps/api/app/core/auth.py` (`get_guard_org_id`); `workspace_id` foreign keys in [database schema](../mental-models/11-database-schema.md) | Review checklist ("permissions/tenant boundaries" in [CONTRIBUTING.md](../../CONTRIBUTING.md)); cross-tenant tests |
| Secret redaction | Secrets are redacted before output, persistence, export and transmission, including exception text. Logging uses stable event names and safe metadata. | [Redaction coverage](data-protection-and-audit-evidence.md#redaction-coverage); [CredentialStore log safety](../mental-models/10-auth-crypto.md#credentialstore--log-safety); [CONTRIBUTING.md coding standards](../../CONTRIBUTING.md#coding-standards) | `log-redaction` check in the Source quality workflow (warn-first); secret-canary tests |
| Credential storage | Credentials are encrypted with AES-256-GCM before the database write and decrypted only at the point of use. API keys and run tokens are stored as SHA-256 hashes. | [Auth and crypto](../mental-models/10-auth-crypto.md); `apps/api/app/core/crypto.py`; [sandbox credential isolation](../modules/security/threat-model.md#sandbox-credentials) | Review; crypto tests |
| Authorization | Every endpoint authenticates the caller; every new endpoint also declares `Depends(require_permission("<seeded permission>"))`. `require_workspace_role` is legacy. | [Authentication and access control standard](../team-os/standards/auth.md); permission list in [CLAUDE.md](../../CLAUDE.md); `require_permission` in `apps/api/app/core/auth.py` | Review checklist; endpoint tests |
| Retention and deletion | Audit retention is configurable and off by default; archiving honors legal holds; audit rows are compacted or archived, not silently deleted. | [Audit retention](audit-retention.md); [retention, archive and legal hold](data-protection-and-audit-evidence.md#retention-archive-and-legal-hold) | Retention tests |
| Auditable changes | Policy and configuration changes write hash-chained audit events that can be verified independently. | [Audit log verification](../audit-log-verification.md); [signed checkpoints](audit-checkpoints.md); [data protection and audit evidence](data-protection-and-audit-evidence.md) | `alembic check` drift test; chain verification command |

## Known gaps

These are documentation gaps, not statements that the controls are absent.

- **Tenant isolation** has no single document. Isolation is described only through schema notes and the review checklist. A short design note listing the scoping dependency per router family and the cross-tenant test pattern is needed.
- **Data deletion** (customer-initiated deletion of non-audit data such as runs, credentials and workflow history) is not documented end to end; only audit retention is. The deletion paths and their audit events should be inventoried.
- **Auditable changes for non-Guard settings** (for example workflow edits) are covered by the `AuditLog` model, but no document lists which mutations emit audit events.

## Probe-burst limiter

`apps/api/app/middleware/probe_burst.py` (constants in `probe_burst_constants.py`) detects clients that generate bursts of probing 4xx responses, added after a 2026-12-20 probing incident.

- **Counts** 401, 403, 404, 405, 410 and 422 per client in Redis (fixed window). **Exempt** (never counted or blocked): `/gateway/*`, `/health`, `/ready`. Gateway 403/451 policy blocks and Guard denials are product behaviour.
- **Client identity** reuses `_client_ip_from` (the `guard_audit_events.client_ip` derivation, `TRUSTED_PROXY_CIDRS`). Stored and logged as a SHA-256 prefix, never the raw IP. No safe IP (no trusted proxy configured but proxy headers present, or every hop trusted) means the request is not counted, so one prober cannot block users behind a shared proxy.
- **Platform proxies without fixed CIDRs** (Render): set `PROBE_LIMITER_XFF_HOPS=2`. Render's edge is Cloudflare: Cloudflare appends the caller's address to `X-Forwarded-For`, then Render appends the Cloudflare edge address, so the caller is the second hop from the right (verified 2026-12-21 from a fixed address: 5 requests, one key, count 5). Client-sent entries stay further left, so they can neither evade the limiter nor frame another client. `1` would key on the rotating Cloudflare edge and never trip. The TCP peer is not usable because uvicorn `--proxy-headers` rewrites it. Default 0 keeps the skip behaviour above. Note: testing from a network with rotating egress (VPNs, some sandboxes) spreads requests across keys and will not trip the limiter; test from a fixed address.
- **On threshold** (default 60 in 300 s): one `security.probe_burst_detected` warning log per client per cool-down (client key, count, up to 10 path templates, status mix; no query strings, bodies or raw IP), one platform Slack alert via `post_platform_alert` (log-only if Slack is unconfigured), and 429 with `Retry-After` for the cool-down (default 900 s).
- **Fails open**: Redis errors log `security.probe_burst_redis_unavailable` (warning, throttled) and the request proceeds.
- **Settings**: `PROBE_LIMITER_ENABLED`, `PROBE_LIMITER_THRESHOLD`, `PROBE_LIMITER_WINDOW_SECONDS`, `PROBE_LIMITER_COOLDOWN_SECONDS`, `PROBE_LIMITER_ALERT_COOLDOWN_SECONDS`, `PROBE_LIMITER_XFF_HOPS`.
- **Limits**: fixed window (a burst split across a boundary needs about 2x threshold); attackers rotating IPs are slowed per IP, not globally; the block applies to the IP, so NAT'd users share fate when behind a shared egress.

## Automated checks

The `Source quality` workflow runs two advisory checks on changed lines
(`tools/source-quality/check_code_quality.py`, rules in
[CONTRIBUTING.md](../../CONTRIBUTING.md#file-size-and-module-boundaries)). They
catch obvious cases only and do not replace review of redaction and tenant
boundaries.
