# Shared contracts reference

Story #2681 (E01-S04). Code: `apps/api/app/contracts/`. Fixtures:
`apps/api/tests/contracts/fixtures/`. Reconciliation notes and the event
envelope rules live in `docs/architecture/shared-contracts.md`; this page is
the consumer reference.

## Fetch the catalogue

`GET /api/v1/contracts` returns JSON Schemas for every entity and the
security-event envelope. It needs a workspace-scoped login and the
`guard.policies.view` permission (viewer and up). It returns static schema
metadata only, never tenant data. Unauthenticated calls get 401/403.

## Entity to existing model map

Contract shapes are references. They add no tables.

| Contract | Existing source of truth |
|---|---|
| `WorkspaceRef` | `workspaces` (`app/models/workspace.py`) |
| `InstallationRef` | `discovered_agents.installation_id`/`device_id`; audit `device_id`, `client_version` (no installation table yet) |
| `IdentityRef` | `users`, `workspace_users`, `agent_identities` (`app/modules/agent_identity/models.py`) |
| `ToolRef` | `guard_developer_tools`, `guard_audit_events.tool_call`/`ai_tool` |
| `McpServerRef` | `mcp_servers` (`app/models/mcp_server.py`); url and auth are never exposed |
| `PermissionRef` | RBAC tables; checked with `require_permission()` |
| `PolicyRef` | `SecurityPolicy`, skill packs, `guard_policy_cache.version_hash` |
| `ActionRef` | `guard_audit_events.tool_call`/`source`; event types |
| `Decision` | `PolicyDecision` (`app/guard/policy_types.py`, canonical `PolicyAction` reused); `guard_audit_events.decision` |
| `ApprovalRef` | `guard_approval_requests`; subset of `GET /guard/approvals` items (no tool input, no emails) |
| `FindingRef`, `AssessmentRef`, `IncidentRef` | Schema only. No tables yet; findings are derived from policy, discovery and watchdog data. See gaps. |
| `EvidenceRef` | `guard_audit_events` hash chain (`entry_hash`, `hash_version`) |
| `EntitlementRef` | `app/modules/entitlements/`, `workspaces.plan` |
| `SecurityEvent` | Envelope over `guard_audit_events` and other emitters; adapter helpers in `app/contracts/entities.py` |

Canonical services are not duplicated: evaluation is `app/guard/policy.py`
(`evaluate_composed`), approvals are `app/modules/guard/approval.py`, audit is
`app/guard/audit.py`. Adapters only reshape their output.

## Versioning and compatibility

- Versions are `MAJOR.MINOR`. Entity catalogue and event envelope are versioned
  separately (`ENTITY_SCHEMA_VERSION`, `CURRENT_SCHEMA_VERSION`).
- Within a major, changes are additive only: new optional fields, new entities,
  new enum values. Each bumps the minor.
- Removing or renaming a field, changing a type or meaning, or making an
  optional field required needs a new major.
- Deprecation window: a deprecated field or major stays supported for one full
  release after its replacement ships. Producers dual-emit during the window.
- Consumers must ignore unknown fields on a newer minor of a known major and
  must reject an unknown major (`parse_event` does this).
- Contract shapes never carry secrets, tool inputs or raw emails. Entity models
  reject unknown fields, so a leak shows up as a test failure.

## Migration policy

Contract changes alone need no migration. A change that touches an ORM model
needs a hand-written Alembic migration in the same PR, with explicit `name=` on
every index, unique constraint and foreign key. Do not run autogenerate.
`test_alembic_check_no_schema_drift` gates merges.

## Examples

Request, response and error fixtures are in
`apps/api/tests/contracts/fixtures/` (`security_event_valid.json`,
`security_event_future_minor.json`, `security_event_unknown_major.json`,
`decision_valid.json`, `approval_valid.json`, `error_*.json`). Tests validate
them against the schemas and against real evaluator, approval and audit output.

## Known gaps

No installation table, Finding table or Incident entity yet; those contracts
are schema-only until the owning stories add storage. Event dedup is in memory
(`InMemoryEventDeduper`); a durable unique index is a follow-up.
