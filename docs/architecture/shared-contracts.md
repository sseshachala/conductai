# Shared agent/tool, security-event and policy contracts

Story: #2681 (E01-S04). Status: first slice. Reconciled against `main` a23d8ee5.

Principle: reuse existing tables and APIs; add only the missing cross-module
contract. No ORM or migration change in this slice.

## Entity reconciliation

Status: **Exists** (reuse as-is), **Partial** (exists, gap noted), **Missing** (no first-class model).

| Entity | Existing model / table / API | Status | Gap |
|---|---|---|---|
| Workspace | `app/models/workspace.py` `workspaces`; `Organization`; `workspace_users` | Exists | None. Tenant key for every event. |
| Agent / installation | `AgentIdentity` (`agent_identities`, `app/modules/agent_identity/models.py`); `discovered_agents` (`device_id`, `installation_id`); `guard_developer_tools` | Partial | `installation_id` is a free string on discovery rows only. No canonical installation table; audit rows carry `hostname`/`os_info`, not an installation id. |
| Identity | `users`, `workspace_users`, `AgentIdentity` (lifecycle, risk tier, owner); audit `clerk_user_id` | Exists | Actor reference is not uniform across tables; the envelope normalizes it (`actor.type` + `actor.id`). |
| Tool | `guard_developer_tools`, `app/core/tool_catalog.json`, `guard_tool_executions`, `capability_catalog.py`, `tool_groups.py` | Partial | Three catalogs, no shared tool id. |
| MCP Server | `McpServer` (`mcp_servers`), `mcp_reconciliation.py`, `discovered_agents.mcp_links` | Exists | Link from discovered MCP config to registered server is by JSON, not FK. |
| Permission | `Permission`/`Role` (`rbac.py`), `require_permission()` | Exists | None. |
| Policy | `SecurityPolicy`, `workspace_custom_rules`, `skill_packs`, `guard_rule_overrides`, `guard_policy_cache`; `policy_engine.py`, `cedar_adapter`, `pep_registry.py` | Exists | Canonical evaluation is `policy_engine`; new modules must call it, not re-implement. |
| Action | `guard_audit_events.tool_call`/`source`, `run_events`, `guard_tool_executions` | Partial | No shared action vocabulary; envelope `event_type` is the proposed one. |
| Decision | `guard_audit_events.decision/rule_id/evaluated_rules/policy_hash`; `guard_approval_requests` (`approval.py`) | Exists | Decision values are strings per writer. |
| Finding | `SecurityPolicy.finding_type/severity`; `discovered_agents.risk_score`; watchdog events; session coverage | Partial | No Finding table. Findings are derived or embedded in other rows. |
| Assessment | `discovery_scans`, `policy_certifications`, `guard_verify_runs`, `run_online_scores` | Partial | No unified assessment entity or id. |
| Incident | `alert_worker`/`alert_dispatch`, `watchdog_events`, `guard_inbox` | Missing | No incident entity (state, owner, linked findings). |
| Evidence | Audit chain (`audit_chain.py` v3 hash, checkpoints, signing, archive, export), `platform_evidence.py`, `trial_evidence.py` | Exists | Chain covers `guard_audit_events` only; other event streams are not chained. |
| Entitlement | `app/modules/entitlements/` (matrix, service, `GET /entitlements/current`), `trial_*`, `guard_spend_budgets`, `workspaces.plan` | Partial | Versioned matrix and checks exist (`plan-entitlements.md`); no per-workspace override table or metering for non-trial limits. |

Canonical APIs to reuse (do not duplicate): policy evaluation
`app/modules/guard/policy_engine.py`; approvals `app/modules/guard/approval.py`
and `guard_approval_requests`; audit `app/guard/audit.py` plus
`app/modules/guard/audit_chain.py`; authorization `require_permission()`.

## Event envelope contract (`app/contracts/`)

`SecurityEvent` fields: `schema_version`, `event_id` (idempotency key),
`event_type`, `occurred_at`, `recorded_at`, `workspace_id` (required tenant),
`installation_id` (nullable), `actor{type,id}`, `correlation{request_id,
correlation_id,causation_id}`, `provenance{source,emitter,emitter_version}`,
`redaction{state,ruleset,redacted_fields}`, `payload`.

### Compatibility rules

1. `schema_version` is `MAJOR.MINOR`. Current: `1.0`.
2. Within a major, changes are additive only: new optional fields, new
   `event_type`s, new enum values. Minor bump for each.
3. Removing/renaming a field, changing a type or meaning, or making an optional
   field required needs a new major. Producers dual-emit for one release;
   consumers must support the previous major for one release.
4. Readers (`parse_event`) accept same major with a newer minor and drop
   unknown top-level fields; they reject an unknown major
   (`UnsupportedSchemaVersion`). Same-minor unknown fields are rejected.
5. Writers always emit the current version.
6. Adding a `SOURCE_SURFACES`/`ACTOR_TYPES` value is a minor bump; the contract
   test pins the constants to the Literal types.

### Idempotency and replay

`(workspace_id, event_id)` is the dedup key; scoped per tenant. Replay with
identical content (ignoring `recorded_at`) is a no-op `DUPLICATE`; reuse of an
id with different content raises `IdempotencyConflict`. A durable store (unique
index on the pair) is a follow-up; `InMemoryEventDeduper` defines semantics.

### Redaction

`build_event` redacts via `app.core.pii.redact_secrets` plus a sensitive-key
check, and records labels/paths (never values) in `redaction.redacted_fields`.
Constructing/parsing an event whose payload still holds secret-like values
fails validation; error output hides input values.

## Follow-ups

See the PR description. Schema changes (installation table, Finding/Incident/
Entitlement) will each need hand-written paired migrations with named
constraints.
