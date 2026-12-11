# FY27 current-code baseline and first delivery batch

Audited December 10, 2026 (America/Chicago), against main commit `4727b0f8fe1473cb471b4f3939bcc6d19e2434bc`. Story: [E01-S01 / #2678](https://github.com/sseshachala/conductai/issues/2678). This is a source/recorded-CI baseline, not production certification or a feature release.

The audit used an isolated checkout. It did not change application code, configuration or production state. The existing working branch and unrelated files were preserved. UI and backend were inspected; CLI verification used isolated fixtures only.

## Decision and first customer outcome

Retain FastAPI/Python, PostgreSQL/SQLAlchemy/Alembic, Redis and Next.js. Reuse the substantial Guard, identity, onboarding, policy, approval, audit and discovery implementation. No measured evidence from this audit justifies a platform rewrite. A bounded Rust evaluation requires a reproducible workload and an agreed improvement threshold; it is outside the local-scan beta critical path.

Deliver **J01: run one account-free local command, inspect actionable redacted findings, and understand supported and unknown coverage**. Follow with J03 guided protection and actual enforcement evidence, then J04 explicitly consented workspace synchronization. The browser entry explains how to run the command; a web page cannot inspect an arbitrary local filesystem by itself.

This narrows the first release, not the program. All original requirements remain mapped in [FY27_PROGRAM.md](FY27_PROGRAM.md), with nine journeys and delivery surfaces in [FY27_DELIVERY_PLAN.md](FY27_DELIVERY_PLAN.md).

## Evidence rules and source authority

“Implemented” below means relevant code exists at the pinned SHA. It does not establish deployed configuration, effectiveness, reliability or customer use. “Partial” means part of the intended journey exists. “Not found” is limited to the inspected source, not a proof of global absence. “Unverified” identifies acceptance not performed here.

All path:line references below refer to the pinned SHA, not the older working branch. API module paths are relative to `apps/api/app/`; web paths are relative to `apps/web/src/`; CLI paths are relative to `packages/conduct-cli/src/conduct_cli/`, unless prefixed otherwise.

Follow existing [AGENTS.md](../../AGENTS.md), [CLAUDE.md](../../CLAUDE.md), [CONTRIBUTING.md](../../CONTRIBUTING.md#coding-standards), scoped guidance, [architecture decisions](../../architecture-decisions/README.md) and [ADRs](../adr/README.md). Preserve accepted ADR outcomes. [ADR-0001](../adr/ADR-0001-guard-enforcement-surfaces-and-trust-boundaries.md) requires surface-specific hard/conditional/advisory/not_supported claims.

Reuse the existing [modernization plan](../modernization/plan.md), particularly T03 quality gates and T05 durable evidence. Its historical findings, manifests and checksums remain static. Its README references working progress files absent from the pinned checkout; reconcile that documentation separately rather than inventing prior completion.

## Backend and shared platform

| Area | Source-backed status | Evidence and remaining work |
| --- | --- | --- |
| Modular backend | Implemented | `main.py:13` assembles existing platform, Guard, identity, federation, telemetry and Lens routers. Extend owned modules. |
| Authentication/workspaces | Implemented; lifecycle partial | `core/auth.py:209` resolves human/machine identity, `:277` checks explicit membership, `:294` supplies fallback selection. `modules/onboarding.py:28` provides shared onboarding. Explicit personal/team semantics and concurrent/idempotent lifecycle still need agreement. |
| Permissions | Implemented; consistency requires review | `core/auth.py:499` and `:616` provide seeded RBAC and `require_permission`. Approval decisions use permission checks at `modules/guard/routers/approvals.py:377`; reconcile credential/role parity on expanded discovery/verification APIs. |
| Tenant isolation | Primitives implemented; deployment unverified | `core/workspace_context.py:16` sets transaction-local context. It is not automatically applied by `core/database.py:101`. Preserve explicit workspace filters and verify restricted-role behavior. |
| Policies and capabilities | Implemented | `modules/guard/models/policy.py:24` defines packs/overrides/revisions; `modules/guard/routers/policies_schemas.py:96` and `:143` expose signed sync and per-surface capabilities. Reuse this vocabulary. |
| Approvals | Implemented; durability verification pending | `modules/guard/approval.py:85` bounds/redacts snapshots and `:337` models decision flow. Verify decision and audit persistence together, including rejection, expiry and retry. |
| Audit/evidence | Substantial implementation; rollout unverified | `modules/guard/models/audit.py:98`, `guard/audit.py:412`, `:569`, `modules/guard/audit_chain.py:135` and `audit_signing.py:323` implement lifecycle, durable writing and verification. Deployed flags/coverage were not inspected. |
| Installation discovery | Implemented, deliberately bounded | `modules/guard/routers/discovery.py:32` accepts complete/partial/failed scans; `:86` ignores claimed protection. `discovery_inventory.py:62` distinguishes configuration/observation/freshness; `mcp_reconciliation.py:37` does not infer enforcement from association. |
| Shared findings/assessments/incidents | First-class planned lifecycle contracts not found | Existing installation records, verify runs and audit events do not replace versioned actionable security findings, assessments or incidents. Define consuming contracts before adding persistence/services. |
| Protection verification | Partial | `modules/guard/routers/verify.py:136` grades configuration; `:303` evaluates simulated policy calls. Neither proves an installed enforcement point prevented an action with no forbidden side effect. |
| Developer plan/entitlements | Trial exists; durable shared layer not found | `models/workspace.py:17` has a free-default plan string. `modules/onboarding.py:71`, `:108` invokes trial seeding; `modules/guard/trial_seed.py:22`, `:81` defines seven-day trial behavior. Separate durable free protection from funded inference trials. |
| Product analytics | Operational analytics exist; activation contract not found | `models/run_analytics_event.py:19` and `modules/telemetry/routes.py:29` cover run outcomes/diagnostics, not a canonical activation/retention/protected-agent funnel. |

## CLI and scanning

The existing command is `conduct guard discover`; top-level `conduct scan` is proposed. Current discovery is not an account-free offline entry point: its flow attempts upload, and default verification can make network requests. `--config-only` does not mean no network. Reuse collectors rather than changing this established command's meaning silently.

`main.py:161` runs auto-update before parsing at `:388`; `log_util.py:150` includes warning/error telemetry. A local scan therefore needs an explicit early offline execution context covering updates, collectors, diagnostics and failure handling. Local reporting must not acquire an account or create unrelated persistent identity as a side effect.

Existing collectors inspect configuration metadata without executing configured third-party commands. Retain passive inspection, bounded parsing, path containment and explicit missing/unreadable/unsupported states. MCP configuration cannot establish the complete dynamically available tool permission set without a separately authorized interaction.

The CLI audit passed **99 tests on Python 3.11** across `test_discovery_inventory.py`, `test_tool_adapters.py`, `test_tool_catalog.py` and `test_log_util.py`. The harness replaced home before imports, blocked socket connections, disabled plugin autoload/cache/bytecode and used temporary outputs. Initial Python 3.9 collection failed because `jsonschema` was unavailable; no dependencies were installed. These are fixture tests, not verification of the actual proposed command.

## User-facing experience

| Step | Existing behavior | First gap to address |
| --- | --- | --- |
| Public entry | `(marketing)/discovery/page.tsx:26`, `:39` links signup and says the full page is forthcoming. Pricing also links signup. | Provide an honest public local-scan entry and delivered-capability wording. No account-free checker/import journey was found. |
| Signup/onboarding | `(app)/AppSegment.tsx:48` gates an existing four-step setup flow. | Align onboarding with scan/protect/prove. `setup/page.tsx:136` must handle failed completion persistence; local UI toggles in `setup/_components/steps.tsx:92` do not establish connection. |
| Inventory | `(app)/theguard/discovery/page.tsx:79` is authenticated/workspace bound, with filters, pagination, evidence and remediation. | Preserve this console; it is not the public/local scan entry. Add typed shared finding/report contracts instead of growing `any` at `lib/api/guard.ts:177`. |
| Evidence and freshness | Discovery distinguishes detection, hooks, MCP configuration and gateway evidence at `:34`, `:136`, `:160`. | Keep unsupported/pending states. `components/guard/GuardShell.tsx:106`, `:223` defaults its live indicator on; drive status from explicit transport/data state, separately from enforcement. |
| Protection | `components/settings/ToolSetupPanel.tsx:92` offers setup commands and linked identity. | Add reviewed local plan/apply/revert and harmless proof. Compliance simulation at `theguard/compliance/page.tsx:90` and provider-backed Try at `theguard/try/page.tsx:253` are different evidence. |
| Sync | `features/guard/connections/sync/Panel.tsx:56` derives coverage from registrations. | Use observed revision/freshness; handle no machines, errors and workspace changes. Registration counts do not prove propagation. |
| Workspace changes | Discovery remounts by workspace at `theguard/discovery/page.tsx:81`. | Extend clearing/cancellation patterns to dashboard and roles. `lib/GuardRoleContext.tsx:108` needs explicit conservative state on a failed reload; server authorization remains mandatory. |
| Commercial wording | Public pages describe 14 days; Try/overview and backend trial seeding describe seven. | Read authoritative entitlement/trial state; do not choose new terms in a UI change. |

Existing discovery regression tests protect evidence labels, failure-versus-empty, pagination and workspace clearing (`theguard/discovery/page.test.tsx:58`, `:112`, `:135`, `:153`). Tool Setup tests cover deployment URL safety, permissions and identity/model clearing. Extend these patterns. Accessibility coverage at `apps/web/e2e/flows/a11y.spec.ts:11` excludes discovery/setup/Try and has known contrast exceptions.

## Coding and operational baseline

- **File size:** 2,208 tracked Python/JavaScript/TypeScript/Rust source candidates under apps/packages/tools/scripts; 102 exceed the 500-line target, including three above the 1,000-line maximum. The [inventory](FY27_CODING_BASELINE.md) records paths/counts. The above-target set includes 69 API Python files and 20 web source TS/TSX files; exceeding the target alone is acceptable when cohesive. Classify generated/third-party files and remaining languages before CI rollout. Preserve historical migrations.
- **Hotspots:** API auth/config/entrypoint, web homepage/dashboard/app-shell state and CLI setup/hooks contain larger modules to consider for maintainability. The CLI `main.py` is exactly 500 lines and need not be split solely to add code. Keep new/modified maintained files cohesive and at most 1,000 lines; avoid unrelated rewrites.
- **Constants/configuration:** Validated settings and shared catalogs exist. Consolidate meaningful scan statuses, reason codes, freshness/limits and report versions into dedicated dependency-light constants/types files. Do not duplicate plan or policy truth across clients.
- **Logging:** `apps/api/app/core/logging.py:6` uses structlog/production JSON; `middleware/logging.py:11` adds trace context and path-only request logging. Structured output alone does not guarantee redaction. Existing CLI/backend diagnostic and evidence paths need bounded context and secret-canary verification before reuse in the free flow. Keep detailed privacy remediation in the appropriate security review.
- **Offline behavior:** Verify no network attempt through updates, warnings, exceptions or telemetry. Preserve JSON stdout and diagnostics on stderr. Do not equate monkeypatched collector tests with actual entry-point acceptance.
- **Standards ownership:** [#2684](https://github.com/sseshachala/conductai/issues/2684) owns changed-file <=1,000 gates, non-blocking 500-line guidance, exact 1,000/1,001 boundary tests, classification, constants/config/logging review and redaction/offline checks. Guidance was consolidated into existing instruction files; the CI implementation is pending.

## Recorded CI evidence

The pinned SHA has successful push runs for [CI](https://github.com/sseshachala/conductai/actions/runs/48684597646), [web-smoke](https://github.com/sseshachala/conductai/actions/runs/48684597628), [Container Security](https://github.com/sseshachala/conductai/actions/runs/48684597617), [Dependency Security](https://github.com/sseshachala/conductai/actions/runs/48684597685) and [License Scan](https://github.com/sseshachala/conductai/actions/runs/48684597746).

The recorded CI jobs include API migration up/down/schema checks, tests, auth coverage, isolated PostgreSQL discovery/federation acceptance, web typecheck/lint and selected Vitest groups. Web smoke records a production build and Playwright smoke/flows. Full logs/test-result artifacts were not audited here.

Limitations matter: `.github/workflows/ci.yml:61` uses `flake8 ... || true`; security workflows include warning-only steps. Success therefore does not mean zero lint/security findings. Discovery and Tool Setup tests are not listed in the inspected explicit Vitest groups. Required branch protection, deployed settings, actual enforcement, production telemetry and customer outcomes remain unverified. No source-file size gate was found in the inspected workflows.

## First implementation batch and file ownership

These are reviewable slices of existing stories, not new competing epics. Assign named maintainers before implementation; lane names below define ownership, not staffing commitments. Contract/design work can progress together; declared story dependencies still gate release.

| Order/lane | Story and concrete slice | File boundary | Acceptance |
| --- | --- | --- | --- |
| 0 — Integration | [E01-S07 / #2684](https://github.com/sseshachala/conductai/issues/2684): install changed-source size/classification gate; agree report fixtures and safe logging boundary. | Existing CI and a small focused checker/test module; one owner for shared gates. | 500/501 are allowed, 1,000 passes and 1,001 fails; renames/deletions/exclusions tested; no blanket exceptions. Relevant CLI/discovery tests run when changed. |
| 1 — Backend/platform | [E01-S02 / #2679](https://github.com/sseshachala/conductai/issues/2679) gap review plus [E01-S04 / #2681](https://github.com/sseshachala/conductai/issues/2681) local report contract slice. Reuse identity/policy models; agree scan/subject/finding/remediation/evidence schemas first. | Dependency-light shared contracts/constants with one owner. Existing auth/onboarding changes stay in a separate PR with their own tests. | Valid/partial/failed reports round-trip across consumers; reject invalid/secret-bearing fields; no database/network needed for local reports. E01-S02 still gates full E01-S04 delivery. |
| 1 — CLI/scanning | [E03-S01 / #2690](https://github.com/sseshachala/conductai/issues/2690): account-free scan entry; [E03-S02 / #2691](https://github.com/sseshachala/conductai/issues/2691): adapt current collectors. Then inventory/checks/report slices in #2692, #2693, #2694 and #2695. | CLI entry dispatch, isolated local scanning context, collectors and report renderer; CLI owner coordinates shared contracts rather than forking them. | Invoke the actual command against fixture homes with network denied. Safe/unsafe/invalid/unreadable/unsupported cases produce honest redacted reports, no implicit upload, no configured-command execution. |
| 1 — Web | [E01-S06 / #2683](https://github.com/sseshachala/conductai/issues/2683) flow/state contract plus [E09-S01 / #2699](https://github.com/sseshachala/conductai/issues/2699) truthful public entry. | Small public discovery components, typed consumer and reviewed UX; preserve console deep links. One owner for shared shell/auth state repairs. | A fresh visitor reaches the real command and understands results/limitations. Browser reporting requires an explicit local-file handoff and browser-compatible analyzer before any checker claim. |
| 2 — Integration | Join J01 report/CLI/web documentation; then [E02-S05 / #2696](https://github.com/sseshachala/conductai/issues/2696) guided protection with Guard owners. | Acceptance fixtures, supported-host challenge and policy/decision/execution evidence; no separate policy engine. | Local first value works without signup. A later harmless blocked challenge has no forbidden side effect and an attributable receipt. Simulations remain separately labelled. |
| 3 — Platform/web | [E01-S03 / #2680](https://github.com/sseshachala/conductai/issues/2680) durable free entitlements and [E03-S05 / #2697](https://github.com/sseshachala/conductai/issues/2697) optional sync. | Canonical entitlement decisions, authenticated ingestion/projection, console consent and workspace selection. Single migration-chain owner. | Explicit opt-in, authorized workspace, bounded/redacted metadata, duplicate/conflict/revocation handling and cross-tenant denial. Local value survives cloud outage. |

Before independently implementing consumers, freeze a small versioned contract fixture: scan ID/schema/rule versions, scope and timestamps, complete/partial/failed status, subjects/installations, findings with safe reason/evidence/remediation, limitations and evidence freshness. Network sync adds authorized workspace/identity, consent and idempotency separately. An empty finding list must not hide failed collection.

Use isolated story branches/checkouts, one owner per contract/migration/lockfile, and sequential integration with fresh-head checks. Parent journeys close only after real consuming surfaces pass integrated acceptance; mocks unblock development but do not complete the journey.

## Remaining acceptance for E01-S01

- [x] Pinned-main backend, UI and CLI source baseline and reusable boundaries.
- [x] Initial source-size inventory and existing-guidance reconciliation.
- [x] Recorded current-main CI status with warning-only limitations.
- [x] Isolated CLI fixture verification; concrete first batch and ownership boundaries.
- [ ] Maintainer architecture/contract review and named delivery capacity/owners.
- [ ] Reproducible latency, throughput, memory and packaging baseline, or explicit scoped deferral accepted in #2678; no Rust result is claimed.
- [ ] Authorized environment/deployment acceptance for supported enforcement paths, tenant DB roles, rollout flags and operational recovery. Link follow-up ownership where separately scoped.
- [ ] Establish actual activation/retention/protection baselines from approved analytics; no customer or financial metric was inferred here.

Keep #2678 open while required evidence or agreed deferrals remain outstanding. Strategy documents are local working changes until committed; this audit did not commit, merge, deploy or implement application features.

## Implementation progress after the audit

The first [local-scan slice](../reference/local-scan.md) shipped as [conduct-cli 0.16.0](https://pypi.org/project/conduct-cli/0.16.0/), separately from the historical pinned-source audit above. [PR #2728](https://github.com/sseshachala/conductai/pull/2728) delivered the code; [PR #2729](https://github.com/sseshachala/conductai/pull/2729) repaired Ubuntu/Python compatibility and added immutable-tag release recovery.

- `conduct scan` dispatches before authenticated startup/update/migration/telemetry. It reuses catalog adapters and a shared bounded reader, produces versioned text/JSON reports and applies four initial configuration checks with remediation.
- Scanning is anonymous and read-only, including on signed-in machines. Reports have a random scan ID, no persistent installation ID and no account association. Project scanning is explicit; failures remain partial/failed. Existing authenticated commands retain their implementation in `conduct_cli.application` behind the stable `conduct_cli.main:main` entry point.
- Protection guidance links the existing explicit login, workspace review, policy preview and tool setup/verification commands. This is guidance, not automatic remediation or proof of installed enforcement.
- Validation: 140 targeted tests passed on Python 3.11, including 41 new scanner/entry-point cases; the same 41 passed on Python 3.9. The full local CLI check accounted for 1,080 passing tests after rerunning the sandbox-blocked localhost callback case with socket permission. All 19 feature PR checks passed, including nine OS/Python combinations. Real-entry-point tests deny network/process/file mutations and Conduct account access. Ruff, whitespace, wheel/sdist metadata and installed-console checks passed.
- Publication: the [recovery workflow](https://github.com/sseshachala/conductai/actions/runs/48701522901) passed source resolution, all three Python release gates and OIDC upload. PyPI metadata confirms the wheel/source archive. A fresh install from public PyPI successfully ran the actual console-script scan with network/process/write attempts denied and an unchanged anonymous home. The user's installed CLI was not upgraded by this verification.
- Pending: authorized report adoption/sync and durable user/workspace/installation association, browser UX, broader security checks and a real enforcement challenge. Existing story dependencies and #2684 CI-gate work remain open; a package release does not close the broader customer journeys.

The credential follow-up shipped as [conduct-cli 0.16.1](https://pypi.org/project/conduct-cli/0.16.1/) in [PR #2730](https://github.com/sseshachala/conductai/pull/2730). New Conduct MCP entries use a pinned bridge and private header command to read the existing owner-private credential store, keeping tokens out of client configuration and command arguments. `conduct mcp harden` previews migration of existing Conduct-owned entries; `--apply` performs the reviewed local change. Unrelated entries and OAuth registrations are preserved. Existing client connections require a restart to use the new configuration.

All 19 PR checks passed. The [release workflow](https://github.com/sseshachala/conductai/actions/runs/48709557652) passed Python 3.9/3.11/3.12 tests, a real pinned MCP proxy initialization/token-refresh test and PyPI publication. A fresh public-package install passed the anonymous scan and hardening-help checks with network/process/write attempts denied. The public wheel's SHA256 was verified before replacing the local candidate; the installed CLI returned complete coverage with zero findings or collection issues. A separately authorized read-only MCP initialization was accepted; no tool calls or runtime-enforcement proof were performed.
