# Changelog

All notable changes to conduct-cli are documented here.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.0.0/)

---

## [Unreleased]

### Added
- Hook events now report `decision_ms`, the time the pre-tool hook spent evaluating policy (#2682). It is kept apart from `duration_ms`, the tool's own run time, so Guard overhead can be measured on its own.

## [0.23.0] - 2026-12-17

### Changed
- `conduct audit verify` (#2839) no longer stops at the first broken row. It reports every break with its kind (`entry_hash_mismatch`, `link_mismatch`, `gap`, `reorder`, `unverifiable`) and classifies hash mismatches as a known post-seal mutation (`session_id` or usage fields changed after sealing, with the field set) or unexplained, then lists the verified segments and "verified continuously since". It still exits 1 on any break; nothing is repaired or rewritten. The result gains `breaks`, `explained_breaks`, `unexplained_breaks`, `segments` and `verified_continuously_since`; `broken` remains the first break.

- `conduct audit verify` (#2839) follows the hash links when file order disagrees with them (for example two rows with the same `ts`): such rows are verified in link order and reported as an explained `position_order_mismatch`. A reorder whose links do not close stays unexplained. Field sets that already explained a row are tried first on later rows, so long exports with many known defects are classified in full.

### Added
- Event origin: hook events (`/guard/events`, `/guard/events/usage`) now carry `hostname`, `os_info` (for example `macOS 15.5 arm64`), `device_id` (the scan sync device id) and `client_version`, sanitized and length-capped. `conduct guard sync` and `tool setup` add `x-conductai-device-id`, `x-conductai-hostname` and `x-conductai-os` to gateway requests: for Claude Code merged into `ANTHROPIC_CUSTOM_HEADERS` (your own header lines are kept; removed on `tool remove`), for Codex as provider `http_headers`. Copilot CLI has no header option.
- `conduct audit verify --allow-known-defects` exits 0 when every break is a known post-seal mutation, and says so. Any unexplained break still exits 1.

## [0.22.0] - 2026-12-16

### Added
- `conduct scan sync` (#2697): opt-in upload of sanitized configuration metadata to the selected workspace's Discovery page. It lists the exact fields before the first upload (`--preview` prints the payload and sends nothing), records agreement per workspace, retries at most 3 times with backoff, reports drift since the last successful sync, and records failed attempts so the next sync catches up. `--monitor` starts background sync, `--status` shows freshness, `--stop` withdraws consent, and `--forget` also deletes this machine's data from the workspace. Plain `conduct scan` is unchanged and stays offline.

### Changed
- `conduct guard watch` only uploads after agreement recorded by `conduct scan sync` for the current workspace, and it now sends the same sanitized fields. Starting it without agreement prints how to opt in. A running daemon stops uploading after `conduct scan sync --stop` or a workspace switch.

## [0.21.3] - 2026-12-16

### Added
- `conduct scan` findings with a Guard command now carry `fix.guard_docs_url`, a link to the supported Guard setup and verification guide (#2695). The text and Markdown reports print it next to the command. The field is additive and optional in `scan-report-v1.schema.json`; `schema_version` stays 1.

### Changed
- `conduct scan` no longer prints the same "No findings" message for partial or failed scans (#2695). A partial scan says the unassessed sources may contain risks, and a failed scan says nothing was assessed. The message for a complete scan is unchanged.

### Fixed
- `conduct guard tool setup --tool <client>` no longer prints "configured" when the client's config folder is missing. It prints `<client>: not installed (config folder ... missing); nothing written.`, exits 1 and leaves `~/.conduct/disabled-tools.json` unchanged. `--dry-run` behaves the same way.
- `conduct guard tool remove` (and `disable`) leaves the client's configuration as it was before setup. When Conduct's entry was the only MCP server, the `mcpServers` key is dropped instead of being left as `{}`, and an emptied `hooks` map is dropped the same way. Other servers, hooks and keys are untouched. Configuration edits no longer leave `*.refresh.lock` files beside the client's config files, and a remove deletes the ones earlier versions left behind for the files it edits.
- `conduct mcp harden` without a sign-in prints `conduct mcp harden needs a Conduct sign-in ... Run: conduct login` and exits 1, like other commands that need a sign-in. It used to exit 2 with only `migration_unavailable`.
- `conduct mcp install` help no longer names the retired `conduct-mcp` command. For Claude Code it now writes the user-scope `~/.claude.json`, the file `conduct guard tool setup --tool claude-code` writes and Claude Code reads, instead of `~/.claude/settings.json`, and only when `~/.claude` exists. An entry an earlier version wrote to `settings.json` is removed by `conduct guard tool remove --tool claude-code`.
- On Windows, a console that can't show a symbol (the default cp1252 code page) now prints `?` in its place. Before, `conduct mcp install` crashed with `UnicodeEncodeError` when `npx` was missing.
- On Windows, configuration edits delete their lock file after closing it, because an open file can't be deleted there.
- The 0.20.0 and 0.20.1 entries named a `guard setup` command, which does not exist. They now name `conduct guard install`, the command that does that work.

### Tests
- Report contract tests run the real entry point with risky configuration for all five clients and a selected project. They check that canary values never reach stdout or stderr in any format, including `--verbose` diagnostics. They also check that output is identical under different hash seeds, that the scan writes nothing, and that a rerun after a manual fix shows the finding resolved.

## [0.21.2] - 2026-12-16

### Changed
- `conduct guard sync` no longer sets Claude Code's `apiKeyHelper`, and `~/.conduct/env` exports `ANTHROPIC_API_KEY` again, as before 0.21.1. A long Claude Code session needs a restart after the Conduct token rotates. An `apiKeyHelper` that 0.21.1 added is left in place and has no effect, because `ANTHROPIC_API_KEY` takes precedence over it.

## [0.21.1] - 2026-12-16

### Fixed
- Long Claude Code sessions through the Conduct gateway no longer fail with `401 Conduct session expired` when the session token rotates. `conduct guard sync` now sets Claude Code's `apiKeyHelper` to `python -m conduct_cli.hooks.api_key_helper`. Claude Code runs it every five minutes and after a 401/403, and it prints the current token, refreshing it first when it expires within five minutes. Because `ANTHROPIC_API_KEY` outranks `apiKeyHelper`, `~/.conduct/env` now has `unset ANTHROPIC_API_KEY` in place of the export when the helper is installed. An `apiKeyHelper` you set yourself is never replaced; in that case the export stays as before. Other provider variables (`OPENAI_API_KEY`, `CONDUCT_GATEWAY_TOKEN`) are unchanged. Scripts that read `ANTHROPIC_API_KEY` for the gateway token should use `CONDUCT_GATEWAY_TOKEN`. Existing shells keep the old exported value until you open a new shell.

## [0.21.0] - 2026-12-16

### Changed
- A local policy that cannot be read, or whose signature does not match the workspace signing key, now follows the workspace fail mode (#2686). With `fail_closed` (the default) the hook blocks the tool call with rule `policy-integrity` and tells you to run `conduct guard sync`. With `fail_open` it allows the call and reports the problem, as before. Workspaces without a signing key are unaffected.
- The pre-tool hook no longer allows tool calls when it cannot run (#2686). If conduct-cli is missing for the hook's Python, the hook input cannot be parsed, or the hook raises an unexpected error, the call follows the fail mode: blocked under `fail_closed` (the default) with a message to run `conduct guard sync`. Post-tool and drain hooks are unchanged.
- Background policy sync verifies the signature of a policy served by the local daemon, as it already did for the API, and refreshes `fail_mode` and `advisory_mode` in `~/.conduct/config.json` from each accepted policy (#2686). The config is replaced atomically.

## [0.20.1] - 2026-12-13

### Fixed
- Hooks no longer run an older conduct-cli than the one you upgraded (#2687). Hook commands used to name the newest `python3.x` on PATH. If `pip install --upgrade conduct-cli` upgraded a different interpreter, the hook kept importing the old code. Before 0.20 that code honored an approval without consuming it. Hook commands now use the interpreter that runs `conduct`.
- `conduct guard install` and `conduct guard sync` check every interpreter named in Conduct-owned hook entries for Claude Code, Codex, Copilot CLI, Cursor and Windsurf. Each check runs `<interpreter> -c` with a 5 s timeout and no shell. The commands move those entries to the CLI's interpreter and print each move, for example `Claude Code hook runtime: /opt/homebrew/bin/python3.11 (conduct-cli 0.14.19) -> /usr/bin/python3 (conduct-cli <new>)`. Other entries and settings are kept.
- `conduct guard status` prints `Hook runtime: MISMATCH ...` with the fix (`conduct guard sync`, or the exact `pip install` command for that interpreter).
- `~/.conduct/hook.py` records the conduct-cli version that wrote it. When the runtime that imports it is older, it prints `[ConductGuard] hook runtime is conduct-cli X but setup wrote Y; run: conduct guard sync` to stderr. If conduct-cli is missing there, it says so. Neither message blocks the tool call by itself.

### Server
- The API refuses the pre-0.20 approval flow (raw surface `claude_code_hook`). Old clients read the request as rejected and block the tool call. Upgrade and run `conduct guard sync`.

## [0.20.0] - 2026-12-13

### Added
- `conduct guard approvals revoke <id> [--reason TEXT]` revokes a pending request, or an approved request that was not used yet (#2687). It explains each refusal: not found in this workspace, already used or decided (409), and missing approver rights (403, needs `platform.approvals.decide`, admin or security role). Without `--reason` it records "Revoked from the Conduct CLI".
- `conduct guard approvals list` shows the lifecycle state (pending, approved, used, rejected, revoked, expired), the requester, the surface and when it expires, was used or was revoked (by whom and why). New `--status used|revoked|expired` filters and `--json`.

### Changed
- Guard approvals are bound and single use (#2687). The pre-tool hook asks `POST /guard/approvals` to gate the exact call. It proceeds only when the server consumed an approval for the same actor, workspace, rule, action payload, policy version and surface. Polling uses the requester-scoped `POST /guard/approvals/{id}/redeem`, so developers no longer time out on a decider-only endpoint.
- Surface-aware waits: Claude Code and Codex wait up to 240 s (or less if the server says so). `conduct guard install` / `sync` now writes `"timeout": 300` on their PreToolUse hook entries, so the client never kills the hook mid-wait. Copilot CLI, Cursor and Windsurf never wait. They deny immediately with "APPROVAL PENDING", the request id, the approval link, the expiry and "retry". An identical retry after approval proceeds once.
- An approval-required action now always fails closed when the Guard API is unreachable, even if the workspace fail mode is `fail_open`.

### Upgrade
- Requires an API with migration `0180` (`/guard/approvals/{id}/redeem`). Re-run `conduct guard sync` to write the new hook timeouts. See `docs/architecture/guard-approvals.md`.

## [0.19.0] - 2026-12-11

### Added
- `conduct scan` findings carry `rule_version`, `ruleset_version`, `confidence` (`high`/`medium`/`low`) with `confidence_basis` (`declared_value`, `pattern_match`, `absence_of_evidence`, `name_heuristic`), a `limitation` on every rule, and a `fix` object: manual steps ending in a rerun, a docs link, `automatic: false`, and for AGENT/PERM rules the client's `conduct guard tool setup|verify` command. Nothing is applied automatically.
- JSON `assessment` summary: coverage (`complete`/`partial`/`failed`) with issue counts, areas never assessed, counts by severity, confidence and rule, and per-client coverage and highest severity. No score or certification is implied.
- `conduct scan --format markdown` prints a shareable, sanitized report; the text report adds an assessment summary and per-finding fixes (the per-finding "Fix:" line is now "Recommendation:").
- Published JSON Schema `scan-report-v1.schema.json` for `--format json`, bundled in the package and printed by `conduct scan --schema`. JSON changes are additive; `schema_version` stays 1.
- `conduct guard tool verify --tool <tool>` reports **configured**, **observed** and **verified** separately and never treats configuration as protection. It runs a harmless canary through the installed Conduct pre-tool hook (Claude Code, Codex, Copilot CLI, Cursor, Windsurf): a benign read that must be allowed and a canary read that the conduct-base `conduct-verify-canary` rule must block. Nothing is read, written or executed and no model is called. It is verified only when the API records both decisions for this installation (`GET /guard/events/verification`). Each run writes `~/.conduct/verification/<tool>.json` with what was proven and when. New flags: `--no-canary`, `--wait`, `--json`, `--strict`.
- `conduct guard tool setup|disable|remove --dry-run` prints a redacted diff of the planned hook and MCP edits and writes nothing.
- Setup, disable and remove keep the previous version of each changed file under `~/.conduct/backups/tool-<tool>-<time>/` with a `manifest.json`.

### Changed
- `conduct guard tool verify` prints a readable summary by default; use `--json` for the full report (previously it always printed the discovery JSON).
- Cursor and Windsurf hook edits use the shared locked, atomic configuration writer (files now end with a newline).
- Hook events reported as `codex-cli` link to the `codex` installation.

### Upgrade
- Canary verification requires an API that serves `GET /guard/events/verification` and conduct-base 2.19.0 or later; older APIs report `verified: not_run` and receive no canary. See `docs/reference/guarded-setup-and-verification.md`.

## [0.18.1] - 2026-12-11

### Fixed
- `conduct scan` no longer suggests `conduct guard tool setup` for clients that already have an enabled, effective Conduct-managed MCP entry; it lists them as already configured and suggests `verify` only. Applies to the text report and JSON `protection_guidance`.

### Changed
- Text report shows readable configuration locations derived from the tool catalog (e.g. `~/.claude.json`, `~/.codex/config.toml`, `$CODEX_HOME/config.toml` for a custom home, `<project>/...`) instead of internal labels such as ".json beside configured tool root"; the `legacy-user` scope reads "user (legacy location)". JSON `source`/`scope` values and inventory IDs are unchanged.
- Per-tool setup/verify guidance is one command each with the list of tools, instead of two lines per tool.
- Inventory lines drop the repeated "tools offered: not assessed"; the section header states it once.

## [0.18.0] - 2026-12-11

### Added
- `conduct scan --fail-on low|medium|high` fails CI only for findings at or above a severity, and `--ignore-rule RULE` (repeatable) stops a rule from affecting the exit code while still reporting it. Pipelines affected by the 0.17.0 rules can adopt them gradually, e.g. `--fail-on high` or `--ignore-rule MCP-004`. `--fail-on-findings` is unchanged (any severity).

## [0.17.0] - 2026-12-11

### Changed
- Ruleset `2026-12-11.1` adds MCP-003 to MCP-006 and PERM-001 to PERM-004, and the new `low` severity. Pipelines using `conduct scan --fail-on-findings` may now exit 1 on configurations that previously passed. JSON output changes are additive; `schema_version` stays 1.

### Added
- `conduct scan` reports per-subject configuration, installation and runtime evidence separately: per-source status (`missing`, `parsed`, `partial`, `invalid`, `unreadable`, `outside_scope`), custom-home origin, per-surface installation presence (Codex CLI and Desktop reported separately), documented scope precedence and a count of MCP names defined in more than one scope. Runtime, version and effective configuration remain `not_assessed` (#2691).
- `conduct scan` adds an `mcp_servers` inventory and a matching text section: one record per configured MCP reference with a stable pseudonymous ID, client, scope, transport, launcher/endpoint shape, authentication evidence kind, declared tool allow/deny settings, disabled state and documented precedence override. Names, commands, hosts, paths and values are withheld; servers are never started or contacted, so offered tools remain `not_assessed`. Malformed tool permission fields are reported as invalid entries (#2692).
- `conduct scan` adds MCP configuration checks (#2693): MCP-003 remote endpoint with no declared authentication (low), MCP-004 unpinned `npx`/`bunx`/`uvx`/`pipx` package (medium), MCP-005 launch through inline shell/interpreter code or an encoded PowerShell command (medium) and MCP-006 disabled TLS certificate verification (high). MCP findings now carry `mcp_server_id` linking them to the inventory record; the new checks add fixed-vocabulary `evidence` and a `limitation`. Severity `low` is new. Ruleset `2026-12-11.1`.
- `conduct scan` adds a `tool_authority` summary and "Tool authority" text section: per-client approval mode and authority level, and per-server grant, tool scope, counts, benign controls, heuristic high-risk categories, unknowns and recommendations, from configuration only. New rules PERM-001 (all tools of a server pre-approved without deny/ask), PERM-002 (Claude Code cross-server wildcard allow), PERM-003 (auto-approval combined with unrestricted MCP tools) and PERM-004 (command, file-write or network tool names running without approval; name heuristic). `not_assessed` permissions stay unknown; ruleset version `2026-12-11.1` (#2694).

### Fixed
- The MCP inventory recognises `--package=<pkg>@<version>` / `--from=<pkg>==<version>` as pinned.
- `conduct guard discover` no longer reports Conduct MCP as configured because a server is named `conduct`. A named entry is reported as `conduct_named_mcp_server` ("named server only"); `mcp_configured` requires the Conduct-managed bridge entry shape (#2692).
- A blank `CLAUDE_CONFIG_DIR`, `CODEX_HOME` or `COPILOT_HOME` falls back to the default home instead of the current directory.

## [0.16.1] - 2026-12-10

### Security

- Conduct MCP setup now writes a pinned `mcp-remote` credential command instead
  of copying agent tokens into client configuration or process arguments.
  The command reads the current owner-private Conduct credential store,
  checks the selected MCP destination and supports refresh after a 401.
- `conduct mcp harden` previews migration of existing Conduct-owned entries;
  `--apply` removes their redundant credential copies while preserving native
  OAuth, custom integrations and connection metadata. Restart affected clients
  to replace running connections. The existing credential store remains in use.

## [0.16.0] - 2026-12-10

### Added

- `conduct scan`: account-free, network-free configuration assessment for Claude Code,
  Codex, Cursor, Windsurf and Copilot CLI using the existing tool catalog adapters.
  Text and versioned JSON reports include remediation for inline MCP credentials,
  remote HTTP endpoints and selected unsafe approval/sandbox settings.
- Explicit project scope, partial/failed coverage, redacted diagnostics and
  `--fail-on-findings` for CI. Scanning does not execute configured commands,
  read Conduct account credentials, change configuration or create a device fingerprint.
- Optional guidance for the existing login, workspace review and tool protection
  commands. Report upload/account adoption and installed-enforcement proof remain separate work.
- `conduct audit verify` checks signed chain-head checkpoints (export trailer, `--checkpoint`, `--keys`, `--require-checkpoint`) and fails when an export ends before the checkpoint head, which detects tail truncation (#2524). New dependency: `cryptography>=41`.
- `conduct audit feed --token-file PATH` (or `CONDUCT_FEED_TOKEN`): authenticate the SIEM feed with a
  workspace-owned, read-only feed token instead of a person's login, so the feed survives staff changes.
- `conduct audit feed --sink splunk-hec|sentinel`: push events to Splunk HEC or the Microsoft Sentinel
  Logs Ingestion API with batching, retry with backoff, and a cursor that advances only after the
  destination acknowledges. Secrets come from files or env vars only.
- PostToolUse now scans `tool_response` for indirect prompt injection (#2384)
  with synced rules that declare `match_content_source: tool_result`. A match
  records a warn event (`routing_meta.content_source = tool_result`) and marks
  the session; when the rule's action is `block`, the next tool call in that
  session is denied once. Hooks cannot intercept the model call or un-run the
  tool, so this is detect-and-gate-next, not prevention. The effective action
  for tool output honours `action_by_source.tool_result`; the shipped
  `proxy-no-prompt-injection` rule warns on tool content (marks the session, no
  deny) and only user text blocks, so an article quoting an override phrase
  cannot lock a session.

---
- `conduct audit feed --format ocsf|ecs|cef`: emit OCSF 1.3 (API Activity), Elastic ECS or CEF
  instead of the native JSON. Hash-chain fields are preserved in every format.
- PostToolUse hook reports the gateway tool-call `correlation_id` (#2168) on
  `/guard/events/usage` when the surface exposes the
  `X-Conduct-Tool-Correlation-Ids` header or a `correlation_id`
  (`conduct_cli/tool_correlation.py`). Claude Code and Codex hooks never see
  gateway response headers, so on those surfaces the field is omitted and the
  API resolves the id from `tool_use_id`.

### Changed
- `conduct audit verify` now checks each row under its own `hash_version`.
  New (v2) rows hash the full audit record, so editing any field of a v2 row in
  an export is detected, not only `ts`, `tool_call` and `decision`. Existing v1
  history and mixed v1/v2 exports still verify. Rows whose payload was archived
  are verified by linkage only and reported as such.
- `conduct audit verify` no longer reports forks from before the 2026-11-04
  audit-append fix as tampering. Two rows that share one `previous_hash`, both
  with valid hashes and both older than the fix, are listed as "known append
  race" and the chain continues. Any other break is still reported.

## [0.15.1] - 2026-11-04

### Fixed
- `.mcp.json` files in parent directories (up to your home folder) are now kept
  current. Claude Code loads MCP servers from them, but the CLI never touched
  them, so an old entry there kept a fixed token that went stale after rotation
  and failed with "invalid token". Token rotation now updates the token in those
  files too, and `conduct guard sync` removes legacy `conduct-guard` entries from
  them (the current `conduct` server registered by sync replaces them).
- `conduct guard sync` no longer writes a token-bearing `conduct` entry to
  Claude Code's user config when the project's `.mcp.json` (here or in a parent
  directory) already has a `conduct` entry that signs in with OAuth. It also
  removes the one it wrote earlier. This stops Claude Code from warning that
  `conduct` is defined in two scopes with different endpoints. Entries you
  wrote yourself are left alone, and other tools are unchanged.

## [0.15.0] - 2026-11-03

### Added
- `conduct audit feed`: continuous pull feed of Guard audit events for a SIEM
  (Splunk, Sentinel, Falcon LogScale, Fluent Bit). Writes NDJSON to stdout or
  `--output`, with `--follow` polling every `--interval` seconds (default 60).
  Uses the agent token over MCP (`get_audit_feed`). The cursor is saved after
  each page, so a restart resumes without gaps or duplicates. Needs the
  `platform.audit_log.view` permission. See `docs/reference/siem-feed.md`.

## [0.14.24] - 2026-11-03

### Added
- Kill switch reaches the developer's machine. When the server reports that an
  admin deactivated this agent identity, the PreToolUse hook blocks every tool
  call (all surfaces) until a different token is stored via `conduct login`.
  Expired or unknown tokens never trigger it.

## [0.14.23] - 2026-11-03

### Fixed
- Rotated agent tokens are written into every MCP client config and
  `~/.conduct/env` that held the old token (Claude Code, Cursor, Windsurf,
  Copilot, Codex, Claude Desktop). Previously only `~/.conduct/config.json`
  was updated, so MCP clients failed with 401 after the 8-hour rotation.

## [0.14.22] - 2026-10-30

### Changed
- The PreToolUse hook now sends the member token (falling back to the agent
  token) as `Authorization: Bearer` on its `/guard/spend/budget-check`
  request, matching the other hook calls. Older servers ignore the header.

## [0.14.21] - 2026-10-14

### Fixed
- `conduct guard sync` pre-approves the gateway key in Claude Code
  (`customApiKeyResponses` in `~/.claude.json`, or `$CLAUDE_CONFIG_DIR`).
  After `conduct login` rotated the agent token, Claude Code treated the new
  `ANTHROPIC_API_KEY` as unapproved and fell back to the claude.ai login,
  whose OAuth bearer the gateway rejects with 401 "Missing or malformed
  Conduct member token". Only the key's last 20 characters are stored, the
  rest of the file is preserved, and nothing is written when Claude Code is
  disabled or its config is missing or invalid.

## [0.14.20] - 2026-10-13

### Fixed
- `conduct guard sync` removes stale Conduct-managed MCP entries from project
  `.mcp.json` (with `--project`) and from Claude Code's per-project entries in
  `~/.claude.json`. Claude Code prefers those scopes over the user-level entry,
  so an old `cond_agt_` header kept returning 401 after login or sync
  refreshed the user entry (#2459). Custom entries are left unchanged.

## [0.14.19] - 2026-10-06

### Changed
- Hosted MCP now defaults to `https://gateway.conductai.ai/mcp`, the gateway
  service with admission control, instead of `https://api.conductai.ai/mcp`
  (#2360). `conduct guard sync` moves existing entries for Claude Code, Cursor,
  Windsurf, Claude Desktop and Copilot to the new host. A saved `mcp_url` of
  `https://api.conductai.ai/mcp` is treated as the old default.
- Native-OAuth MCP entries move too and keep their OAuth registration. The
  issuer is unchanged, and the gateway now advertises its own resource
  metadata.
- Copilot's MCP server key is now `conduct`, the same as in other tools. The
  legacy `conduct-guard` key is renamed in place, keeping any native-OAuth
  configuration.
- `conduct tools remove` also cleans up Conduct-managed entries left on the
  previous hosted MCP host.

### Notes
- Requires the backend change that makes
  `/.well-known/oauth-protected-resource/mcp` report the host it is served
  from. Deploy the backend before publishing this release.
- Custom and self-hosted deployments are unchanged.
- Run `conduct guard sync` after upgrading.

## [0.14.18] - 2026-10-02

### Added
- On-prem console login and deployment-aware API, MCP, and Gateway configuration.
- Shared tool catalog and setup, verify, disable, and remove commands for Claude
  Code, Codex, Copilot CLI, Cursor, and Windsurf.
- MCP inventory and registration review, Gateway connectivity verification, and
  session usage evidence with request identifiers for spend reconciliation.
- Managed Copilot configuration and approved Gateway model routing.

### Fixed
- Complete CLI login when browsers leave idle callback connections open.
- Preserve UTF-8 configuration during managed credential cleanup on Windows.
- Improve Codex usage attribution and preserve user-owned tool configuration
  during repeated setup and removal.

### Notes
- Requires the matching Conduct backend for the new tool and usage features.
- Cursor and Windsurf configuration support does not imply verified native
  runtime coverage. Missing usage remains unavailable, not zero spend.
- Run `conduct guard sync` after upgrading to update managed tool configuration.

## [0.14.17] - 2026-09-28

### Added
- Collect deduplicated session input/output usage for Codex and Claude Code from
  local usage records, separately from individual tool execution events.
- Install session lifecycle usage hooks through `conduct guard sync`.

### Fixed
- Handle Copilot usage counter resets and large logs, and establish a baseline
  when hooks begin during an existing session.
- Isolate usage cursors across workspace changes and retries without importing
  historical usage or double-counting cached and reasoning tokens.
- Preserve native Copilot MCP OAuth configuration during Guard sync.

### Notes
- Requires the multi-client session-usage API deployed with #2287. After upgrading,
  run `conduct guard sync` and restart Codex, Claude Code, and Copilot CLI.
- Copilot usage requires a persisted shutdown record. Missing usage stays
  unavailable; hook usage does not create Gateway spend receipts.

## [0.14.16] - 2026-09-28

### Added
- Copilot session hooks collect input/output token deltas from persisted shutdown counters and send a separate session usage event to Flight Recorder. Cache input is included once; cost remains unavailable.
- Resumes and upload retries do not duplicate counters. Existing historical sessions are not backfilled; missing or reset counters remain unavailable.
- Requires the API session-usage endpoint deployment, then `conduct guard sync` and a Copilot restart. Usage appears after session shutdown (or the next resume), not on each tool call. Abrupt exits without a shutdown record cannot report usage.

### Fixed
- Refresh expired CLI credentials on hook upload HTTP 401 and retry once for
  both policy events and usage events, including Claude Code and Codex hooks.
- Serialize CLI/hook refresh rotation and preserve events when authentication
  cannot recover. Back off for 60 seconds, bypassing the cooldown after a new
  credential is saved. Existing dead letters still require explicit replay.

## [0.14.15] - 2026-09-27

### Changed
- Check configured Conduct Gateway connections during `conduct guard discover`
  by default. Use `--no-verify-gateway` to skip the check; explicit
  `--verify-gateway` remains supported.
- Recognize Claude Code's inherited Gateway URL, with settings taking precedence.
- Limit checks to canonical Conduct HTTPS endpoints using the CLI credential,
  without redirects, provider credentials, prompts, or paid inference requests.

### Notes
- Connection verification is not proof of tool inference traffic or upstream
  provider-key validity. External gateways remain unverified.
- Deploy the API/web changes from #2268 for connection timestamps, freshness,
  current-versus-legacy inventory filtering, and updated hook remediation.

## [0.14.14] - 2026-09-27

### Changed
- Share one privacy-preserving collector between Guard discovery and watch.
- Deduplicate findings by device and installation; distinguish installed tools,
  running executables, and possible integrations from dependency manifests.
- Report configuration, recent hook evidence, and freshness separately instead
  of treating configuration as proof of protection.
- Remove secret-file scanning and process-argument uploads from discovery.
- Link supported hook reports to installation identity and report upload failures.

### Notes
- Server-backed discovery evidence requires the API deployment containing
  migration 0153. Upgrade, run `conduct guard sync`, restart the tool, then run
  `conduct guard discover` and inspect Guard Discovery.
- Native Linux, Windows and macOS tests passed on Python 3.9, 3.11 and 3.12.

## [0.14.13] - 2026-09-27

### Changed
- Split Guard CLI implementation into focused modules for setup, policy,
  hooks, MCP, instructions, Gateway configuration, discovery, watch,
  reporting, verification, Booster, and shared helpers.
- Preserve existing command flags and compatibility imports through
  `conduct_cli.guard`. This release does not change discovery or enforcement
  behavior; it provides the modular foundation for subsequent improvements.

### Tests
- Add module import, compatibility export, command dispatch, and packaged
  policy asset regression checks.

## [0.14.12] - 2026-09-27

### Changed
- Successful browser login redirects to the Conduct-hosted confirmation page,
  with a message to close the tab and return to the terminal.

### Fixed
- Validate callback state and complete token exchange before displaying login
  success. Failed authentication no longer shows a success page.
- Keep credentials out of the confirmation URL and disable callback caching
  and referrer forwarding.

## [0.14.11] - 2026-09-27

### Added
- Explicit Copilot CLI detection, fresh MCP setup, and managed pre/post-tool
  hooks on macOS, Linux, and Windows via `conduct guard sync`.
- Shared policy enforcement for Copilot tool calls and session-linked execution
  outcomes without estimating model token usage. Existing model routing is unchanged.

### Fixed
- Isolate Codex Gateway credentials using `CONDUCT_GATEWAY_TOKEN` instead of the
  shared `OPENAI_API_KEY`. Sync refreshes managed shell credentials and the macOS
  app-launch environment. Restart Codex after syncing.

### Notes
- Copilot Guard checks time out with a deny after 20 seconds. Copilot's outer
  hook timeout remains fail-open; user hooks are not tamper-proof policy hooks.
- Native OS/Python CI passed; live authenticated Copilot sessions remain untested.

## [0.14.10] - 2026-09-17

### Fixed
- Auto-heal `~/.conduct/env` (and `env.ps1` on Windows) for the
  0.14.9 gateway URL migration. Existing installs from before 0.14.9
  still had `api.conductai.ai/gateway/v1/*` written into their env
  file; the constant flip alone did not rewrite the file. `main()`
  now runs a conservative in-place migration on every invocation —
  URLs matching the exact old default are replaced with
  `gateway.conductai.ai/gateway/v1/*`; custom/self-hosted URLs are
  left untouched. One-time announce line prints on the first run
  that migrates the file.

## [0.14.9] - 2026-09-17

### Changed
- Default gateway and MCP URLs now point at `gateway.conductai.ai` (the
  isolated gateway service introduced in the 6-series scaling work,
  epic #2057). `api.conductai.ai/gateway/*` and `api.conductai.ai/mcp`
  continue to work — same image serves both — but new `conduct login` /
  `conduct guard install` invocations pick up the new URL automatically.
  Existing installs are unaffected until they re-run setup.

## [0.14.4] - 2026-09-13

### Added
- `conduct guard sync` enables Claude Code Gateway model discovery so `/model`
  lists only the deployments allowed by the active workspace Gateway Profile.

## [0.14.3] - 2026-09-13

### Fixed
- Dead-letter replay removes legacy client-supplied actor fields so the API can
  bind retained events to the authenticated Agent Identity token.

## [0.14.2] - 2026-09-13

### Added
- `conduct guard replay-events` safely requeues retained hook audit events
  after a delivery fix, with `--dry-run` and `--limit` controls.

### Fixed
- Hook event and PostToolUse usage delivery now authenticate with the current
  Agent Identity token without persisting it in journal files.
- Command-like audit summaries are encoded across ingress to avoid false WAF
  rejections, then decoded before server-side storage.
- `conduct guard status` now reports the existing hook heartbeat instead of
  silently falling back to "never observed."

## [0.14.1] - 2026-09-13

### Fixed
- `conduct guard sync` no longer installs a shell alias that removes
  `ANTHROPIC_BASE_URL` when Claude Code starts. That alias bypassed the Guard
  gateway while the status table incorrectly reported Claude Code as routed.
- Sync removes only the exact legacy bypass previously generated in POSIX and
  PowerShell profiles; unrelated user-defined Claude aliases remain untouched.

---

## [0.14.0] - 2026-09-13

### Added
- `conduct guard sync` now configures Codex to use Conduct's canonical
  OpenAI Responses gateway. Use `--no-codex-proxy` to retain an existing
  Codex model provider intentionally.
- Guard hooks write a data-minimal local heartbeat so `conduct guard status`
  can report whether interception is active.
- Permanently rejected or repeatedly failing journal events move to a private
  dead-letter directory instead of blocking later activity delivery.

### Changed
- Generated provider URLs now match the canonical gateway routes:
  `/gateway/v1/anthropic`, `/gateway/v1/openai/v1`, and
  `/gateway/v1/perplexity`.
- Codex hook installation removes duplicate current registrations and stale
  registrations from the retired `~/.conductguard/hook.py` location.
- `conduct guard status` reports queued and dead-letter journal counts.

---

## [0.13.0] - 2026-09-12

### Removed
- **Security-loop code surface deleted.** The `conduct emit finding`
  and `conduct test security` commands, plus the
  `_maybe_emit_security_finding` classifier, are gone. Same job (blocked
  / warned / approved decisions) now lives server-side inside Guard
  rules — one source of truth instead of duplicated client + server
  logic.
- Dropped the `security_scanner` slug from `_ALL_SLUGS` and
  `_FRIENDLY_NAMES`. The `security-scanner.yaml`, `security_loop.yaml`,
  `security-autopilot-fix.yaml`, and `threat-modeler.yaml` playbooks
  were deleted from the server in #1846; the CLI's slug lists still
  referenced the scanner. `conduct install --all` or
  `conduct install security_scanner` would previously fail with
  "playbook not found."
- `security_patch_updater` (a different, still-shipping playbook) is
  untouched.

### Related
- Backend: migration 0123 dropped the `security_findings` and
  `security_config` tables + related columns, and created the
  `guard_inbox` table + trigger + 30-day backfill (Guard's new triage
  surface).
- Frontend: `/secure/` route retired; **Guard → Inbox** is the new
  triage entry point.

---

## [0.11.0] - 2026-09-08

### Added
- **Block-receipt printer.** When a Guard rule blocks a Claude Code tool
  call, the hook now mints an audit-row id client-side and prints a
  bordered stderr callout with a clickable receipt URL:
  ```
  ┌────────────────────────────────────────────────────────────────┐
  │ [ConductGuard] Blocked: bash cannot rm the workspace           │
  │ → Receipt: https://conductai.ai/theguard/blocks/01JAX...       │
  └────────────────────────────────────────────────────────────────┘
  ```
  Clicking the URL lands on a Lens receipt page seeded with four
  pre-canned prompts ("Why did this block?", "Show me the rule",
  "What would have allowed it?", "Draft an exception"). Falls back to
  ASCII (`+---+`) on cp1252 stderr so Windows terminals don't crash.
- `boxed_stderr()`, `web_url_from_api()`, `hook_receipt_url()` helpers in
  `conduct_cli.hooks.base`. Self-host installs can override the web-app URL
  via `web_url` in `~/.conduct/config.json`.

### Changed
- `post_event()` now sends the pre-minted `receipt_id` in the
  `/guard/events` payload so the audit row PK matches what the user saw on
  stderr.

### Requires
- Backend deployed with `HookEvent.receipt_id` support (see #1712 / PR
  #1718). Older backends silently drop the field — the receipt URL still
  prints but the link 404s until the backend is updated.

---

## [0.10.0] - 2026-08-26

### Changed
- **BREAKING (client-side)**: `conduct mcp install` no longer registers the
  local `conductguard-mcp` / `conduct-mcp` stdio binaries. It now writes
  `npx -y mcp-remote https://api.conductai.ai/mcp --header "Authorization:
  Bearer <token>"` configs into Claude Code, Cursor, Windsurf, VS Code
  Copilot, and Codex. One bridge, one endpoint, one policy source — server
  is the only place policy is evaluated. Run `conduct mcp install` after
  upgrade to cut over your local AI-tool configs; the writer replaces
  stale `conduct-mcp` command entries automatically.
- **REMOVED**: `conduct-mcp` and `conductguard-mcp` entry points deleted
  from `pyproject.toml`. `conduct_cli/mcp_server.py` (365 lines) and
  `conduct_cli/guardmcp.py` (497 lines) deleted. Local
  `policy.json`-based evaluation removed — all policy lives on the
  server, always current. Native Python stdio bridge tracked in
  [#1229](https://github.com/sseshachala/conductai/issues/1229) for
  enterprise SBOM requirements (no Node dep, pinnable via pip).

### Requirements
- `npx` on PATH (Node.js 18+). `conduct mcp install` fails helpfully if
  missing.

### Related
- [#1219](https://github.com/sseshachala/conductai/issues/1219) —
  consolidate to one Conduct MCP. This release ships Phase 3b + M3.
- [#1230](https://github.com/sseshachala/conductai/issues/1230) —
  Phase 5 retirement of the legacy `/guard/mcp` route, deferred until
  after Aug 31 demo.

---

## [0.9.2] - 2026-08-13

### Fixed
- Pretouse hook: content-flag stripping. `_bash_scan_target` now strips values of content flags (`--body`, `--body-file`, `-b`, `--message`, `-m`, `--description`, `-d`, `--title`, `-t`, `--comment`, `-c`, `--note`) before decode-scan, so pack regexes no longer fire on natural-language prose passed to `gh pr create --body`, `git commit -m`, etc. Argv, subcommands, non-content flag values, paths, and env vars are preserved.
- Companion pack change: `conduct-nist-ai-rmf` bumped 1.0.0 → 1.0.1 with `nist-govern-policy-bypass` narrowed to explicit CLI-flag, env-var, and config-assignment forms.

### Notes
- Restores pyproject.toml (accidentally wiped in the 0.9.1 bump commit). Sister repo and PyPI were still at 0.8.7 — this release ships every change since (obfuscation pre-decode, endpoint-attack pack authoring skips, dev-repo sentinel, hook exclusions, and the prose-scan fix).

---

## [0.9.1] - 2026-08-09

### Added
- Pretouse hook: `endpoint-attack`, `no_recon_fs`, and `no_network_egress` rule prefixes added to DOC_SENSITIVE_RULE_PREFIXES so pack authoring in a Conduct source repo (with the `.conduct-dev-repo` sentinel) does not self-trigger.

### Notes
- Ship the new `conduct-endpoint-attacks` skill pack (10 rules covering reverse shells, SSH/cloud credential file reads, cloud metadata recon, cron/systemd/launchd persistence, download-pipe-shell, and secret-read-then-egress chains — MITRE ATT&CK mapped) via `conduct sync` after upgrading.

---

## [0.9.0] - 2026-08-09

### Added
- Pretouse hook: obfuscation pre-decode. Every input is also scanned in base64-, hex-, URL-decoded, ROT13, and NFKC-normalized variants before rule matching. Encoded override payloads can no longer bypass pattern rules.
- Rules can opt in to decoded-only matching by setting `"scan": "decoded"`. Otherwise every pattern rule now scans both raw and decoded variants automatically.

### Notes
- Ship the new `conduct-prompt-injection` skill pack (30 rules covering override, role hijack, delimiter escape, system-prompt disclosure, encoded canaries, unicode tag smuggling, credential exfiltration, and more) via `conduct sync` after upgrading.

---

## [0.8.9] - 2026-08-09

### Security (#1049)
- Pretouse hook: removed `/docs/` and `/apps/web/src/` from DEV_PATH_MARKERS — those substrings appear in most Next.js/documentation projects and previously caused doc-sensitive framework rules (IRS 1075, ISO 42001 responsible-use, NIST/EU AI docs) to silently skip in customer repos.
- Remaining Conduct-specific dev markers now require a `.conduct-dev-repo` sentinel file at the repo root to activate. Without the sentinel, all framework rules apply on every path.

---

## [0.8.8] - 2026-08-08

### Fixed (#1048)
- Pretouse hook: doc-sensitive rules (IRS 1075, ISO 42001 responsible-use, NIST measure/govern-doc, EU AI PII) no longer false-fire on developer source paths (`apps/api/`, `packages/conduct-cli/`, `docs/`, etc.)
- Pretouse hook reads a rule's `except_paths` field for declarative per-rule exclusions
- ISO 42001 `responsible-use` pattern narrowed to require LLM invocation proximity (`anthropic.messages.create`, `openai.chat.completions.create`, etc.) instead of matching any occurrence of the word "model"
- Block/warn messages now prepend `[rule_id]` so users know which rule fired
- Guard sync propagates `except_paths` and `source_pack` fields to the client policy

### Added
- `conduct import-cedar <file>` — import a Cedar policy bundle as a Guard pack; `--install` flag installs the pack in one step

---

## [0.7.3] - 2026-07-06

### Fixed
- `conduct guard discover` now correctly detects Codex as covered by reading `~/.codex/config.toml` and `hooks.json` instead of the non-existent `mcp.json`
- Discover scan 500 error resolved — agents are deduped by (framework, source) before upsert to avoid unique constraint violation

---

## [0.7.2] - 2026-07-06

### Fixed
- `conduct verify` now reads the `ts` field from API events; was previously looking for `timestamp`/`created_at` which do not exist

---

## [0.7.1] - 2026-07-06

### Fixed
- `no-rm-rf` rule now maps to OWASP A04 (Excessive Agency)
- `no-sudo` rule now maps to OWASP A09 (Privilege Escalation)

---

## [0.7.0] - 2026-07-06

### Added
- Hash-chain audit log — every guard event records `previous_hash` and `entry_hash` (SHA-256 chain); verify integrity with `GET /guard/events/audit/verify`
- Advisory mode — `advisory_mode` flag on guard config; when enabled, all actions are logged as "audited" instead of blocked; hook exits 0; MCP returns ALLOWED; `conduct guard sync` shows an `advisory` badge
- Decision BOM — `policy_hash` column on every audit event snapshots the active policy version at decision time
- `conduct verify [--evidence FILE] [--strict] [--format text|json]` — maps guard events to OWASP Agentic Top 10; `--strict` exits 1 in CI if any blocked events are present
- Fail-closed on policy eval error — `deny_on_error` flag (default true); policy engine errors record a blocked audit row with `rule_id=policy_eval_error` instead of silently allowing

### Changed
- Updated marketing and docs framing to "structurally impossible" for tampered audit claims

---

## [0.6.37] and earlier

See git history for earlier releases.
