# ConductAI FY27 — user journeys and parallel delivery

Parent initiative: [#2668](https://github.com/sseshachala/conductai/issues/2668). Story index: [FY27_PROGRAM.md](FY27_PROGRAM.md).

All lanes follow [existing coding/contribution requirements](../../CONTRIBUTING.md#coding-standards): target 500 physical lines per maintained source file, allow cohesive files up to a 1,000-line maximum, keep constants in separate cohesive modules, use validated configuration and structured redacted logging. The integration lead verifies these requirements for every implementation PR; E01-S07 tracks the CI gate and legacy inventory.

Status: execution design and acceptance requirements. This document does not claim that proposed screens, routes or workflows are already implemented. Public features remain gated by implementation and verification. Financial, customer and other business records remain private.

## How the user uses ConductAI

| Journey | Persona | Goal | Entry point | Observable acceptance |
| --- | --- | --- | --- | --- |
| J01 | Developer, no account | Get a first local security result | Run the proposed conduct scan command on a supported machine. | A network-denied CLI journey finds seeded problems, preserves user configuration and never prints synthetic secrets. |
| J02 | Visitor / MCP maintainer | Check MCP configuration in the browser | Open the free checker, paste a configuration and choose Scan. | The real page handles safe, unsafe, invalid and oversized input accessibly; no configuration or credential leaks into analytics. |
| J03 | Developer / authorized workspace owner | Enable and verify Guard protection | Choose Protect or follow the relevant setup command from a finding. | A harmless denied operation has no forbidden side effect; authorized evidence shows the actual verdict. Reject/timeout/retry/remove paths work. |
| J04 | Developer, team owner or security owner | Monitor a workspace and act on findings | Opt into sync and open the workspace overview or discovery/module page. | A real synced fixture changes the correct workspace UI; other tenants and unauthorized roles cannot read or mutate it; stop/opt-out and outage recovery work. |
| J05 | AI engineer / application security owner | Assess an agent and verify remediation | Choose a supported target and test suite in Validate or CI. | Run a real isolated assessment through queued/running/completed/partial/failed/cancelled states. Denied actions stay contained; unauthorized or stale policy publication fails. |
| J06 | Team administrator / agent owner | Adopt as a team and manage authority | Create/select a team workspace, invite a member and review the plan or agent identity. | Invited and revoked users see correct access; forged roles/delegation are denied; billing replay/cancellation and credential revocation preserve the documented security behavior. |
| J07 | Security analyst / authorized responder | Investigate and contain an incident | Open an alert or Sentinel incident. | Seeded events produce the correct alert/timeline. Cross-tenant searches and unauthorized containment fail; no claim covers unmanaged traffic. |
| J08 | Compliance owner / CISO / authorized reviewer | Prepare evidence for a security review | Open Assurance, select a framework/time window and inspect coverage or risks. | An authorized reviewer reproduces a redacted bundle from source evidence; stale/partial/denied cases and tamper checks are visible. |
| J09 | Founder / growth and product owner | Acquire users and validate the business | Use the reviewed website, tutorial, launch and private commercial workflow. | A new user follows real published onboarding to first value. Commercial claims trace to measured data; external communications require their own authorization. |

```mermaid
flowchart TD
  A[Developer or visitor] --> B[Local scan without an account]
  A --> C[Free browser MCP checker]
  B --> D[Findings with evidence and safe fixes]
  C --> D
  D --> E[Fix configuration and rescan]
  D --> F[Choose supported Guard protection]
  F --> G[Authenticate and select workspace when required]
  G --> H[Review setup and policy]
  H --> I[Harmless enforcement verification]
  I --> J[Inspect actual decision and evidence]
  J --> K[Optional metadata sync and continuous overview]
  K --> L[Authorized security assessment]
  L --> M[Review remediation and retest]
  K --> N[Team adoption and plan management]
  K --> O[Incident investigation and scoped response]
  K --> P[Control evidence and assurance reports]
```

The flow is a sequence of user goals. It is not permission to execute live tests, publish content, contact prospects, alter a production policy or bill a customer.

## J01 — Get a first local security result

**Persona:** Developer, no account

**Entry:** Run the proposed conduct scan command on a supported machine.

**User flow:** Detect supported agents and MCP references → show findings and evidence → explain a safe fix → rerun.

**Backend / local processing:** Local collectors, bounded parsers and shared scanner rules. The first result needs no cloud API, login, update request or telemetry.

**Saved state and evidence:** Redacted local report, rule/schema version, coverage, timestamps and partial/unknown states.

**End-to-end proof:** A network-denied CLI journey finds seeded problems, preserves user configuration and never prints synthetic secrets.

**Owning stories:** [E03-S01](https://github.com/sseshachala/conductai/issues/2690), [E03-S02](https://github.com/sseshachala/conductai/issues/2691), [E03-S03](https://github.com/sseshachala/conductai/issues/2692), [E03-S04](https://github.com/sseshachala/conductai/issues/2695), [E04-S01](https://github.com/sseshachala/conductai/issues/2693), [E04-S02](https://github.com/sseshachala/conductai/issues/2694).

## J02 — Check MCP configuration in the browser

**Persona:** Visitor / MCP maintainer

**Entry:** Open the free checker, paste a configuration and choose Scan.

**User flow:** Explain where processing occurs → validate input → show actionable results → link local scanning or protection.

**Backend / local processing:** Reuse scanner contracts/rules; prefer browser-local processing. Any server-backed processing needs explicit privacy and input/abuse controls.

**Saved state and evidence:** Results identify assessed input/rule version and limitations; no secret-bearing configuration is published or retained by default.

**End-to-end proof:** The real page handles safe, unsafe, invalid and oversized input accessibly; no configuration or credential leaks into analytics.

**Owning stories:** [E04-S03](https://github.com/sseshachala/conductai/issues/2698), [E09-S01](https://github.com/sseshachala/conductai/issues/2699).

## J03 — Enable and verify Guard protection

**Persona:** Developer / authorized workspace owner

**Entry:** Choose Protect or follow the relevant setup command from a finding.

**User flow:** Authenticate when required → select/create workspace → review proposed setup/policy → apply with appropriate authority → run a harmless verification → inspect evidence.

**Backend / local processing:** Existing onboarding, identity, policy, approval, adapter and enforcement paths; configuration ownership and effective-policy verification.

**Saved state and evidence:** Workspace/identity/installation/policy version plus correlated decision and execution evidence. Configured, observed and verified are distinct.

**End-to-end proof:** A harmless denied operation has no forbidden side effect; authorized evidence shows the actual verdict. Reject/timeout/retry/remove paths work.

**Owning stories:** [E01-S02](https://github.com/sseshachala/conductai/issues/2679), [E01-S03](https://github.com/sseshachala/conductai/issues/2680), [E02-S01](https://github.com/sseshachala/conductai/issues/2686), [E02-S02](https://github.com/sseshachala/conductai/issues/2687), [E02-S03](https://github.com/sseshachala/conductai/issues/2688), [E02-S04](https://github.com/sseshachala/conductai/issues/2689), [E02-S05](https://github.com/sseshachala/conductai/issues/2696).

## J04 — Monitor a workspace and act on findings

**Persona:** Developer, team owner or security owner

**Entry:** Opt into sync and open the workspace overview or discovery/module page.

**User flow:** Review inventory and coverage → inspect a finding → follow remediation → rescan → confirm the updated state.

**Backend / local processing:** Authenticated metadata sync, inventory reconciliation, finding lifecycle, canonical policy/events APIs, polling or supported live updates and consent-aware metrics.

**Saved state and evidence:** Authorized inventory/findings/events with freshness, provenance, consent and explicit empty/partial/denied/unavailable states.

**End-to-end proof:** A real synced fixture changes the correct workspace UI; other tenants and unauthorized roles cannot read or mutate it; stop/opt-out and outage recovery work.

**Owning stories:** [E01-S05](https://github.com/sseshachala/conductai/issues/2682), [E01-S06](https://github.com/sseshachala/conductai/issues/2683), [E03-S05](https://github.com/sseshachala/conductai/issues/2697), [E04-S06](https://github.com/sseshachala/conductai/issues/2702).

## J05 — Assess an agent and verify remediation

**Persona:** AI engineer / application security owner

**Entry:** Choose a supported target and test suite in Validate or CI.

**User flow:** Review scope/authorization → start contained run → see progress/cancel → inspect findings/report → review a policy draft → authorize publication → retest.

**Backend / local processing:** Authorized isolated execution, worker lifecycle, versioned test/scoring/report contracts, reviewed policy APIs and CI integration.

**Saved state and evidence:** Assessment status, target/test/policy versions, result evidence, reviewed diff, approver and retest comparison.

**End-to-end proof:** Run a real isolated assessment through queued/running/completed/partial/failed/cancelled states. Denied actions stay contained; unauthorized or stale policy publication fails.

**Owning stories:** [E05-S01](https://github.com/sseshachala/conductai/issues/2703), [E05-S02](https://github.com/sseshachala/conductai/issues/2704), [E05-S03](https://github.com/sseshachala/conductai/issues/2705), [E05-S04](https://github.com/sseshachala/conductai/issues/2706), [E05-S05](https://github.com/sseshachala/conductai/issues/2707), [E05-S06](https://github.com/sseshachala/conductai/issues/2708).

## J06 — Adopt as a team and manage authority

**Persona:** Team administrator / agent owner

**Entry:** Create/select a team workspace, invite a member and review the plan or agent identity.

**User flow:** Assign permitted roles → manage owned identities/credentials → inspect usage/limits → upgrade or cancel under validated terms.

**Backend / local processing:** Workspace membership, permission checks, shared entitlements, billing-provider lifecycle and existing agent identity/delegation/revocation services.

**Saved state and evidence:** Membership/ownership/grants, subscription and entitlement state, idempotent billing events and audit records; invoices differ from provider cost estimates.

**End-to-end proof:** Invited and revoked users see correct access; forged roles/delegation are denied; billing replay/cancellation and credential revocation preserve the documented security behavior.

**Owning stories:** [E01-S02](https://github.com/sseshachala/conductai/issues/2679), [E01-S03](https://github.com/sseshachala/conductai/issues/2680), [E06-S01](https://github.com/sseshachala/conductai/issues/2709), [E06-S02](https://github.com/sseshachala/conductai/issues/2710), [E06-S03](https://github.com/sseshachala/conductai/issues/2711), [E06-S04](https://github.com/sseshachala/conductai/issues/2712), [E09-S06](https://github.com/sseshachala/conductai/issues/2725).

## J07 — Investigate and contain an incident

**Persona:** Security analyst / authorized responder

**Entry:** Open an alert or Sentinel incident.

**User flow:** Inspect severity and source evidence → review timeline → assign/triage → authorize scoped containment → verify effect → restore with authority.

**Backend / local processing:** Existing detections/notifications plus incident correlation/search; reviewed MCP quarantine and credential/grant revocation where supported.

**Saved state and evidence:** Incident ownership/status, source event IDs, delivery state, authorized response and observed propagation/in-flight limits.

**End-to-end proof:** Seeded events produce the correct alert/timeline. Cross-tenant searches and unauthorized containment fail; no claim covers unmanaged traffic.

**Owning stories:** [E07-S01](https://github.com/sseshachala/conductai/issues/2713), [E07-S02](https://github.com/sseshachala/conductai/issues/2714), [E07-S03](https://github.com/sseshachala/conductai/issues/2715), [E07-S04](https://github.com/sseshachala/conductai/issues/2716), [E06-S03](https://github.com/sseshachala/conductai/issues/2711), [E04-S06](https://github.com/sseshachala/conductai/issues/2702).

## J08 — Prepare evidence for a security review

**Persona:** Compliance owner / CISO / authorized reviewer

**Entry:** Open Assurance, select a framework/time window and inspect coverage or risks.

**User flow:** Review gaps → assign treatments → inspect source evidence → generate a scoped bundle → verify/export it.

**Backend / local processing:** Versioned framework mappings, risk/evidence collection, authorized report generation, retention/legal holds and protected download/export.

**Saved state and evidence:** Control/evidence versions, freshness, risk decisions and report provenance; missing evidence is visible and mappings do not imply certification.

**End-to-end proof:** An authorized reviewer reproduces a redacted bundle from source evidence; stale/partial/denied cases and tamper checks are visible.

**Owning stories:** [E08-S01](https://github.com/sseshachala/conductai/issues/2717), [E08-S02](https://github.com/sseshachala/conductai/issues/2718), [E08-S03](https://github.com/sseshachala/conductai/issues/2719), [E08-S04](https://github.com/sseshachala/conductai/issues/2720).

## J09 — Acquire users and validate the business

**Persona:** Founder / growth and product owner

**Entry:** Use the reviewed website, tutorial, launch and private commercial workflow.

**User flow:** Publish authorized useful material → measure qualified activation/retention → run consent-based onboarding and bounded pilots → review pricing and commercial evidence privately.

**Backend / local processing:** Existing content/docs infrastructure and consent-aware analytics; billing or lifecycle services only where the story requires them. Research and business planning artifacts need no new customer API.

**Saved state and evidence:** Reviewed public assets and private customer, pricing and financial records with dated evidence and owners.

**End-to-end proof:** A new user follows real published onboarding to first value. Commercial claims trace to measured data; external communications require their own authorization.

**Owning stories:** [E09-S01](https://github.com/sseshachala/conductai/issues/2699), [E09-S02](https://github.com/sseshachala/conductai/issues/2721), [E09-S03](https://github.com/sseshachala/conductai/issues/2722), [E09-S04](https://github.com/sseshachala/conductai/issues/2723), [E09-S05](https://github.com/sseshachala/conductai/issues/2724), [E09-S06](https://github.com/sseshachala/conductai/issues/2725), [E09-S07](https://github.com/sseshachala/conductai/issues/2726), [E09-S08](https://github.com/sseshachala/conductai/issues/2727).


## Every story declares its delivery surfaces

Each story records:
1. Persona, entry point and the task the user completes.
2. UI, CLI or CI surface; screen/flow and a reviewed prototype when needed.
3. Backend/local-processing contract, authorization and job/lifecycle behavior.
4. Saved data, provenance, event/state transitions and privacy/retention.
5. Loading, empty, validation, partial, denied, offline, stale and failure states that apply.
6. End-to-end verification from a real supported entry point to visible outcome and authoritative state.
7. Owner, dependencies, release conditions and appropriate operational/rollback evidence.

Library and infrastructure stories may mark a screen or new API **N/A with a reason**, while linking their consuming journey. Their contract can be completed independently; the parent customer journey closes only after its consumers are integrated. Research, docs and business stories produce reviewed artifacts and measured outcomes rather than unnecessary application features.

Mock contract fixtures can unblock design and component development. Fixture-only screens are not production acceptance. A backend endpoint or a rendered screen by itself does not close an integrated feature journey.

## Epic coverage matrix

| Epic | UI / CLI | Backend / contracts | State / evidence | Integrated acceptance |
| --- | --- | --- | --- | --- |
| [E01](https://github.com/sseshachala/conductai/issues/2669) | Define the navigation, screen/CLI entry points, permission-aware workspace states and real overview data for the journeys. E01-S06 owns flow prototypes and shared UI states; infrastructure stories identify their consumers. | Reuse auth/workspace/policy services and define versioned request/response/event contracts. Assign ownership for shared model/migration changes. | Workspace, identity, inventory, finding, assessment, event/evidence and entitlement IDs, provenance, retention and idempotency. | Integrated UI/CLI-to-service journeys and negative authorization cases; internal design/release stories deliver reviewed artifacts with explicit UI/API N/A where appropriate. |
| [E02](https://github.com/sseshachala/conductai/issues/2670) | Policy list/editor/diff, approval request and decision, guided setup/verification and activity/evidence views. Show the actual decision and whether execution is known. | Canonical policy evaluation, approval, supported hooks/MCP/gateway paths, budgets, redaction, audit and effective-policy state. | Reviewed policy version, actor/workspace/installation/request correlation, approval lifecycle and decision/outcome evidence. | Drive a harmless supported client action from setup through allow/block/approval and visible evidence, including denied roles, timeout, retry and recovery. |
| [E03](https://github.com/sseshachala/conductai/issues/2671) | Local command/help/progress, human-readable and JSON reports, evidence and fixes. Optional console inventory/sync controls are delivered only after consent/authentication. | Local collectors/parsers/scanner contracts for first value; cloud ingestion/reconciliation and monitoring only for the opted-in flow. | Local results plus optional sanitized workspace inventory/findings with stable installation IDs and explicit coverage/freshness. | Run the actual offline entry point, then the separate consented sync-to-console journey. Missing or unreadable configuration is partial/unknown. |
| [E04](https://github.com/sseshachala/conductai/issues/2672) | Free checker input/results/error states, permission explanations, directory/report revision/freshness views, linked badges and reviewed drift actions. | Shared configuration/permission rules and safe analysis contract; approved intelligence publication/reporting and enrolled MCP review APIs. | Versioned findings, assessed revision/rule version, evidence/limits, catalog digests and review history. No submitted secrets become public. | Exercise the real checker/local consumer and report/badge links with benign, unsafe, malformed, stale and unauthorized fixtures. |
| [E05](https://github.com/sseshachala/conductai/issues/2673) | Target/scope/test selection, authorization review, queued/running/progress/cancel states, findings/report detail, policy diff/review and retest comparison; CI is a first-class client. | Contained test execution/jobs, case/result/scoring/report contracts, reviewed policy deployment and repeatable CI/retest interfaces. | Assessment lifecycle, target/test/policy versions, results, evidence, approver and remediation/retest links. | A real authorized isolated assessment moves through observable lifecycle states and reviewed remediation; denied actions have no forbidden side effects. |
| [E06](https://github.com/sseshachala/conductai/issues/2674) | Identity list/detail, installation/owner links, role/delegation views, credential rotation/revocation confirmation and transaction approval/evidence. | Reuse identity/workspace/federation/delegation and credential APIs; server-authorized least privilege, propagation and transaction limits. | Owners, lifecycle/grants/scopes/expiry, credential sessions, revocation and authorization/transaction audit evidence. | Use permitted and denied actors through create/link/rotate/revoke/delegate/transaction journeys, including stale sessions and cross-tenant cases. |
| [E07](https://github.com/sseshachala/conductai/issues/2675) | Alert inbox/detail, severity/source evidence, incident assignment/status, timeline/search, reviewed containment and restoration. | Detection/notification routing, incident correlation/search, authorized containment and supported evidence export. | Source IDs/timestamps, baseline and coverage state, incident owner/status, delivery/review/response records and retention. | Seed controlled events, observe the real alert/timeline, perform authorized scoped response and show propagation, missing data and unsupported coverage. |
| [E08](https://github.com/sseshachala/conductai/issues/2676) | Framework coverage/gaps, risk register/detail, evidence inspection, report/export and role-appropriate enterprise overview. | Shared control/risk/evidence/report services with protected downloads, provenance, review, retention and legal holds. | Framework/control versions, owned risks/treatments, evidence freshness, assessment/incident links and signed/integrity-verifiable reports where supported. | A reviewer follows a control to actual source evidence and a safe report bundle; stale/partial/denied/tampered evidence is handled explicitly. |
| [E09](https://github.com/sseshachala/conductai/issues/2677) | Truthful public product/tool/docs/pricing pages, real onboarding and plan-management paths, reviewed consent/unsubscribe experiences and private commercial artifacts. | Content and metadata analytics use existing infrastructure; billing, entitlements or lifecycle services are required only for those stories. | Consent-aware funnel/cohort facts and billing state; customer, pricing and financial artifacts stay private. | Follow a fresh visitor through delivered first value and permitted team adoption. Internal research/content/pilot stories use reviewed artifacts and measured outcomes rather than inventing screens or APIs. |

## Parallel execution next session

Start together with [E01-S01](https://github.com/sseshachala/conductai/issues/2678): reconcile current main, verify what exists, identify the first user journey and agree ownership and initial contracts. The optional Rust evaluation is outside the first developer-release critical path.

After that shared pass, use three implementation lanes and one integration lead:

| Lane | Initial work | Ownership / boundary | Integration gate |
| --- | --- | --- | --- |
| Backend / platform | E01-S02 authentication/workspaces; E01-S04 shared contracts; then E01-S03 entitlements and supporting APIs | Auth, canonical APIs, shared models/events and migrations. Coordinate gateway reliability E01-S08 as priority requires. | Versioned contracts, permission/tenant tests, paired migrations and actual state available to consumers |
| Web experience | E01-S06 journey wireframes/navigation and screen states; E09-S01 public entry path; then checker and console consumers as contracts become available | Next.js pages/components/accessibility and typed API clients. Start design from agreed contracts; preserve existing deep links. | Real API integration, honest empty/error/stale states and user-visible end-to-end acceptance |
| CLI / scanning | E03-S01 offline command; E03-S02 detection; then E03-S03 inventory and E04-S01/S02 checks | CLI, collectors, adapters, local reports and scanner rules; no implicit cloud traffic | Network-denied entry-point verification, redacted findings and web/backend contract conformance |
| Integration lead | Security/release gates E01-S07, acceptance/data review, integration tests, conflict resolution and sequential merges | Shared acceptance contracts, review queue and release evidence; not an extra competing implementation branch | J01/J02 first value, then J03 real enforcement and J04 optional ongoing use |

These lanes describe work that can start or progress concurrently. An existing dependency still gates delivery: designing a screen can start from an agreed contract, while its release waits for the actual API and authoritative state.

### Subsequent parallel waves
- After inventory/finding contracts are ready, configuration checks E04-S01 and permission checks E04-S02 can run independently.
- After Guard surface acceptance E02-S01, approvals E02-S02, audit/data protection E02-S03 and budgets E02-S04 can progress in parallel within agreed file ownership.
- After the isolated Validate framework E05-S01, injection/exposure cases E05-S02 and authority/approval cases E05-S03 can progress concurrently once their respective prerequisites are ready.
- After Sentinel detection E07-S01, alert delivery E07-S02 and correlation E07-S03 can progress concurrently.
- UX design, documentation drafts, reviewed content and customer discovery preparation can progress alongside engineering; public claims and launches wait for delivered evidence.

### Rules that keep parallel work safe
- Use an isolated checkout/worktree and a small PR per story or reviewable slice.
- Assign one owner for a shared contract, model, migration chain or lockfile change. Other lanes coordinate through that owner.
- Agree schema versions, IDs, authorization, request/response/error samples, events and failure semantics before independently implementing consumers.
- Resolve contract changes explicitly rather than letting each lane invent a different API or data model.
- Merge sequentially with fresh-head checks and integration acceptance; do not bulk-merge overlapping branches merely because isolated checks passed.
- Security-critical auth, enforcement, credential and tenant changes require the agreed human review and security verification before release.
- Parent-child GitHub links are configured. Story dependencies are linked in descriptions; native blocked-by relationships are not configured.
- Do not start all nine epics at once. Start with the smallest complete user journey and increase concurrency only when ownership, contracts and review capacity support it.

## Next-session starting point

The [current-main baseline](FY27_BASELINE.md) now records reusable code, remaining gaps, verification limits and the first backend/UI/CLI batch. Start with the E01-S07 standards gate and E01-S04 report contract slice, then the E03-S01 actual offline entry point and E01-S06/E09-S01 public flow. Keep the E01-S02 dependency for full shared-platform delivery. Review the J01–J03 acceptance slice and assign named owners; integrate one complete journey before widening scope. No application implementation or production verification was completed by the audit.

