# Guard approvals: binding, single use and surface-aware waits

Story: #2687 (E02-S02), slices 1 and 2. Related: #1140 (original HITL flow), #2686 (surface failure
behavior), #1335 / #1916 (reviewed policy publishing).

A Guard rule with `action: approval` pauses an agent action until a person decides. This page
covers how an approval is bound to one request, how it is used exactly once, and what each surface
does while a decision is pending.

## Contract

An approval is honored only when **all** of these match the request that created it:

| Binding | Source | Stored as |
|---|---|---|
| Workspace | authenticated workspace | `workspace_id` |
| Actor | Clerk user id, else a SHA-256 fingerprint of the machine credential (never the raw token) | `requester_actor` |
| Rule | matched rule id | `rule_id` |
| Action payload | SHA-256 of canonical JSON `{tool, input}` (sorted keys, domain-separated, computed **before** redaction) | `action_hash` |
| Policy version | effective `guard_policy_cache.version_hash` for the persona when the request was created | `policy_version` |
| Surface | normalized label (`claude-code`, `codex`, `copilot-cli`, `cursor`, `windsurf`, `lens`, `proxy`, `workflow-agent`, MCP client label) | `surface` |
| Expiry | `timeout_at` (rule `approval_timeout_sec`, default 30 min) | `timeout_at` |

Lifecycle (`apps/api/app/modules/guard/approval_binding.py`):

- **pending**: an identical retry reuses the pending row. Approvers are not notified again.
- **approved**: the next identical retry consumes it with one conditional
  `UPDATE ... WHERE status='approved' AND consumed_at IS NULL AND <all bindings> RETURNING id`.
  Only one concurrent caller can win. A consumed approval never authorizes another call.
- **rejected / revoked**: terminal. The identical action keeps being denied until `timeout_at`.
  After that a new request can be raised.
- **timed_out**: swept lazily on read. A retry creates a new request.
- A changed payload, another actor, workspace, rule or surface, or a policy version change never
  matches. The caller gets a new pending request, or an explicit denial when it polls a known
  request (`/redeem`).
- Storage or evaluation errors deny. An approval-required action never fails open.

Constraint `ck_guard_approval_consumed_approved` keeps `consumed_at` on approved rows only.
`ck_guard_approval_status` adds `revoked`.

## API

| Endpoint | Permission | Purpose |
|---|---|---|
| `POST /guard/approvals` | `guard.policies.view` (viewer and up) | Requester gate: consume, reuse pending, deny or create. Returns the wait contract. |
| `POST /guard/approvals/{id}/redeem` | `guard.policies.view` | Requester poll for one known request. Consumes it once when approved. Another actor or tenant gets 404. |
| `POST /guard/approvals/{id}/decide` | `platform.approvals.decide` (admin, security) | Approve or reject (unchanged; row lock, 409 on non-pending). |
| `POST /guard/approvals/{id}/revoke` | `platform.approvals.decide` | Revoke a pending, or approved but unused, request. 409 once it is used. |
| `GET /guard/approvals?status=` | `platform.approvals.decide` | Approver list. `status` is `pending`, `approved` (approved and still unused), `used` (approved and consumed), `rejected`, `revoked`, `timed_out` or `all`. `counts` has the same keys. |
| `GET /guard/approvals/{id}` | `platform.approvals.decide` | Approver detail. |

List and detail rows (`ApprovalOut`) carry `state` (`pending`, `approved`, `used`, `rejected`, `revoked`,
`expired`), `requester_actor` (`user:<clerk id>`, `workflow:<id>`, or `token:` plus the first 12 characters of
the credential fingerprint), `surface`, `timeout_at`, `consumed_at`, `revoked_at`, `revoked_by_email` and
`revoked_reason`. `tool_input` is the redacted snapshot stored at creation; the raw payload is never stored.

The web Approvals page (`/theguard/approvals`) shows these states with requester, surface and expiry. It shows
Approve/Reject on pending rows and Revoke (reason required) on approved-but-unused rows, only to users whose
`/me/permissions` include `platform.approvals.decide`. A 403 on the list shows an access message. The CLI has
`conduct guard approvals list [--status ...] [--json]` and `conduct guard approvals revoke <id> [--reason]`.

The requester endpoints only use the viewer-level permission because every response is bound to the
caller's own identity. Previously the hook polled `GET /guard/approvals/{id}`, which requires
`platform.approvals.decide`. A developer's poll therefore got 403 and the hook timed out even after
approval.

Gate response (`GateOut`): `decision` (`proceed` | `pending` | `denied`), `id`, `url`, `status`,
`client_wait_sec`, `expires_at`, `consumed`, `retry_hint`, `message`.

## Behavior per surface while an approval is pending

`client_wait_sec` comes from `SURFACE_CLIENT_WAIT_SEC` (server). It is capped by the CLI's
`CLIENT_MAX_WAIT_SEC` and by the time left before `timeout_at`.

| Surface | Wait | Installed hook timeout | While pending | After approval |
|---|---|---|---|---|
| Claude Code (hook) | up to 240 s, polling `/redeem` | `timeout: 300` on the PreToolUse entry | Prints request id and link, opens the approval page, then waits. If no decision arrives: exit 2 with "APPROVAL PENDING ... retry". | Proceeds once in the same call if approved during the wait. Otherwise the next identical call proceeds once. |
| Codex (hook) | up to 240 s, when the hook detects Codex (`CODEX_*` env); otherwise 0 | `timeout: 300` | Same as Claude Code | Same |
| Copilot CLI | 0 | `timeoutSec: 30`; the wrapper kills the child at 20 s | `permissionDecision: deny` with the hook's own "APPROVAL PENDING" text (id, link, expiry, retry) | Identical retry proceeds once |
| Cursor | 0 | `timeout: 25`, `failClosed: true` | `permission: deny`, `user_message` = pending text | Identical retry proceeds once |
| Windsurf | 0 | none (wrapper 20 s) | Exit 2 with the pending text on stderr | Identical retry proceeds once |
| Lens chat (`lens_adapter`) | 0 | n/a | Tool result `{"error": "PENDING approval ...", "approval_pending": true, "approval_request_id", "approval_url", "expires_at"}` | Identical tool call proceeds once |
| Conduct MCP server (`/mcp`) | 0 | n/a | `isError: true`, `_approvalPending: true`, `_approvalId`, `_approvalUrl`, text with retry hint | Identical `tools/call` proceeds once |
| MCP `guard_check` (`/guard/mcp`, `/mcp`) | 0 | n/a | Returns the stable `PENDING approval` marker text (id, link, expiry, retry hint). A random MCP session id no longer matters. | Returns `ok` once for the identical call |
| LLM gateway (proxy) | 0 | n/a | HTTP 428 `guard_approval_required` with `approval_request_id`, `approval_url`, `expires_at`, `retry_hint` | The identical request body proceeds once. Rejected or revoked: 403 `guard_approval_denied`. |
| Workflow brain/agentic block tool calls (MCP and built-in) | 0 | n/a | Tool result `[approval_pending] PENDING approval ...` with id, link, expiry and retry hint; run event `brain_tool_call` with `approval: pending` and `approval_request_id`. The tool is not called. | The identical call (same tool and arguments) proceeds once, in this or a later run of the same requester. Rejected or revoked: `[approval_denied]`. |
| Workflow `guard` block | run pauses | n/a | Run paused. The decision resumes or cancels it (unchanged). | n/a (bound to run and block) |

If the Guard API is unreachable for an approval-required call, the hook now blocks with "approval
service unavailable - approval-required actions fail closed", **even when the workspace fail mode
is `fail_open`**.

## Workflow brain and agentic blocks (slice 2)

`runtime/blocks/brain_tools.py` checks Guard rules before every brain tool call. Before slice 2 an
`action: approval` hit was only audited and the tool ran (silent allow). Now
`runtime/blocks/brain_approval.py` sends the hit to the shared `approval_binding.gate`:

- Surface `workflow-agent`, persona `agent` (the same ruleset the runtime matches), payload hash over the
  full tool name (`server__tool` for MCP) and arguments, `session_id` = run id.
- Requester: `runs.triggered_by` (set by the server, never read from run state). A Clerk user id gives
  `user:<id>`, the same key that user has on other surfaces. Runs without a human trigger (schedule,
  webhook) are bound to `workflow:<workflow id>`. With neither, the gate denies.
- The gate runs in its own database session. Any error there denies with `[approval_denied] ... approval
  service unavailable`. The gate call sits outside the rule-matching `try`, so a failure cannot fall
  through to the tool call.
- These rows have no `source_run_id`/`source_block_id`, so deciding them never tries to resume a run. The
  workflow `guard` block keeps its own resume flow (surface `workflow`, unbound rows).

## Reconciliation against main (39ff7c1b)

| Acceptance criterion | Before this slice | After slice 1 | Evidence |
|---|---|---|---|
| Bind to actor | Partial: stored, never checked. MCP reused any prior approval in the same session and rule. | Implemented | `approval_binding.py`, `test_guard_approval_binding_postgres.py::test_approval_is_not_honored_for_a_different_request[actor]` |
| Bind to workspace | Implemented (queries workspace-scoped) | Implemented; cross-tenant tests added | `...::test_cross_tenant_approval_is_not_honored`, surfaces tests |
| Bind to action payload | Missing: the hook created a new request per call, and MCP reused one approval for any payload | Implemented (canonical hash) | `[payload]` case, MCP/Lens/gateway changed-argument cases |
| Bind to policy version | Missing (`policy_hash` only on audit rows) | Implemented | `...::test_stale_policy_version_is_not_honored` |
| Bind to expiry | Partial: decision deadline only; an MCP approval stayed valid for the whole session | Implemented (use requires `timeout_at > now`) | `...::test_expired_approval_is_not_honored` |
| Bind to surface | Stored only | Implemented | `[surface]` case |
| Approve / reject | Implemented (row lock, 409) | Kept; `apply_decision` also refuses non-pending rows | `...::test_reject_and_revoke_are_terminal` |
| Timeout | Partial: hook waited 300 s with no hook timeout set (Claude Code kills the hook earlier and treats it as non-blocking); server expiry 30 min | Implemented: server wait contract, explicit 300 s hook timeout, 240 s wait cap | CLI `test_pretooluse_approval_e2e.py::TestInstalledTimeouts`, API `test_wait_contract_per_surface` |
| Revoke | Missing | Implemented (`/revoke`, terminal). Slice 2: CLI `approvals revoke`, web Revoke button, list shows used/revoked/expired | `test_revoke_endpoint_blocks_use`, `test_consumed_approval_cannot_be_revoked`; slice 2: `test_guard_approval_list_postgres.py`, CLI `test_guard_approvals_revoke.py`, web `theguard/approvals/page.test.tsx` |
| Retry | Broken: hook polled a decider-only endpoint; the MCP server and Lens never created a request; the gateway never honored an approval | Implemented on every surface | `test_guard_approval_surfaces_postgres.py` |
| Atomic consumption | Missing (approved = reusable) | Implemented (conditional UPDATE) | `test_concurrent_consumers_only_one_wins`, `test_concurrent_retries_through_gate_proceed_once` |
| Clear pending state | Partial: Copilot, Cursor and Windsurf showed a generic block | Implemented (explicit pending text with id and link) | CLI `test_copilot_forwards_only_guard_deny_text`, `test_editors_show_pending_message` |
| Workflow brain/agentic tool approvals (MCP and built-in) | Missing: an approval rule was audited and the tool ran | Slice 2: bound, single use, explicit pending, fail closed | `test_guard_approval_workflow_postgres.py` (pending then single use, changed arguments, other requester and tenant, unattended runs bound to the workflow, expiry, stale policy, reject/revoke, 6-way concurrency, storage failure) |
| Publish policy only via permission-checked reviewed versions; effective vs saved state | Partial / unverified (gateway v2 drafts publish via `guard.policies.edit`; Lens reviewed publishing #1335/#1916 open) | Implemented in slice 3 for workspaces that publish a version; see [guard-policy-publishing.md](guard-policy-publishing.md) | `test_guard_policy_publish_postgres.py` |

## Limitations and remaining scope

- Workflow `guard` block approvals resume their run and are not single-use consumables (unchanged).
- Workflow brain tool approvals cannot wait inside a turn. The model gets the pending result; the identical
  call proceeds once after approval. If the Guard rule lookup itself fails, the runtime keeps its earlier
  behavior (logs and continues without a verdict) for every action, not only approvals. Only a matched
  approval rule is guaranteed to fail closed.
- Lens actor proposals (`glens/actor`) were already bound: approval executes the stored, redacted
  input server-side. They were not changed.
- Codex wait depends on the hook detecting Codex from its environment. Undetected Codex runs use the
  no-wait contract (explicit pending deny), never fail open.
- The binding guarantees the action that was approved is the one that runs. It cannot stop a modified
  local client from skipping the hook. Hooks remain client-side enforcement (see #2686).
- Old CLI clients (conduct-cli 0.11 to 0.19) are refused. See [Pre-0.20 clients](#pre-020-clients).
- Acceptance criterion 3 (reviewed policy publishing, effective vs saved/stale UI) is covered by slice 3:
  [guard-policy-publishing.md](guard-policy-publishing.md). Publishing or rolling back a version changes
  the `v<N>-` prefix of the policy hash, so approvals bound to an older version are not honored.

## Pre-0.20 clients

conduct-cli 0.11 to 0.19 sent `surface: "claude_code_hook"` (that exact raw string, from every hook
surface) to `POST /guard/approvals`. It then polled `GET /guard/approvals/{id}` every 3 s for up to
300 s and ran the tool as soon as `status` was `approved`. It never consumed anything. With an
approver's credential the same approval could run the action again. A missing `id` counted as
"unavailable", which those clients allow under `fail_open`.

Real-client check (#2687): `pip install --upgrade conduct-cli` upgraded a different interpreter
than the one in the Claude Code hook command. The hook kept running 0.14.19 against the new API.

What the server does now (`approval_legacy.py`):

- A gate call with the raw surface `claude_code_hook` is never evaluated, consumed or matched. The
  server stores a terminal `rejected` row with surface `legacy-cli`, no action hash and the decision
  reason "Upgrade conduct-cli to >=0.20.0 ... then run: conduct guard sync". It returns
  `decision: denied` with that row's `id` and `url`. Approvers are not notified.
- An old client polling with decide rights reads `status: rejected` and blocks the tool call on its
  first poll. Without decide rights the poll gets 403 until its 300 s deadline and then blocks, as it
  always did.
- The refused row has no action hash, so it never blocks the same action from an upgraded client.
  An approval created through the new flow is never visible to, or consumed by, an old client.
- New clients send a normalized label (`claude-code`, `cursor`, ...). The hyphenated alias
  `claude-code-hook` still maps to `claude-code`. The approver list, detail, decide and revoke
  endpoints are unchanged. Refused rows show as `rejected` with surface `legacy-cli`.

Client side (the next conduct-cli release after 0.20.0): hook commands use the interpreter that runs `conduct`
(`sys.executable`), not the newest `python3.x` on PATH. `conduct guard install` and `sync` read the
conduct-cli version of every interpreter named in Conduct-owned hook entries (Claude Code, Codex,
Copilot CLI, Cursor, Windsurf). They move those entries to the CLI's interpreter and print each
move. `conduct guard status` reports a mismatch and the fix. `~/.conduct/hook.py` stores the version
that wrote it and prints a one-line warning to stderr when its runtime is older.

Limit: a pre-0.20 hook whose client kills it before 300 s (no `timeout` on the hook entry) is
governed by that client's timeout behavior. Upgrade and run `conduct guard sync`.

## Rollout and rollback

- Migration `0180_guard_approval_binding` only adds nullable columns, an index and check constraints.
  Existing rows keep NULL bindings and cannot be consumed by hook, MCP, Lens or gateway retries.
  Approvals pending at deploy time must be requested again.
- Rollback: `alembic downgrade 0179` maps `revoked` rows to `rejected` (still terminal), then drops
  the columns. Older code ignores the consumed state, so after a rollback approvals become reusable
  again within their window.
