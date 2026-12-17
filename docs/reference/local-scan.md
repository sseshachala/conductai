# Local scan and account handoff

Release: conduct-cli 0.16.0. Stories: [E03-S01](https://github.com/sseshachala/conductai/issues/2690), [E03-S02](https://github.com/sseshachala/conductai/issues/2691), [E03-S04](https://github.com/sseshachala/conductai/issues/2695) and [E02-S05](https://github.com/sseshachala/conductai/issues/2696). These stories are not fully closed by this slice.

## Run locally

Upgrade the installed package, then scan locally:

```sh
python -m pip install --upgrade conduct-cli
conduct scan
conduct scan --format json
conduct scan --project /path/to/project
conduct scan --format json --fail-on-findings
conduct scan --format json --fail-on high --ignore-rule MCP-003
conduct scan --format markdown > scan-report.md
conduct scan --schema > scan-report-v1.schema.json
```

No account, API token, workspace or environment override is required. Use `conduct scan` directly; authenticated global options such as `--server` and `--token` are rejected for this command. Normal package installation may need network access; the scan itself does not.

The scanner reuses the bundled tool adapters and bounded JSON/TOML reader. It inspects supported configuration for Claude Code, Codex, Cursor, Windsurf and Copilot CLI. It does not enumerate processes, execute configured commands, query MCP servers or call an inference provider. Project configuration is included only with explicit `--project`, without recursion. Missing selected projects, unreadable/malformed/oversized files, invalid server maps and rejected path escapes produce incomplete coverage.

Existing startup, auto-update, environment migration and authenticated telemetry are loaded only for other CLI commands. Scan diagnostics are allowlisted structured metadata on stderr; `--verbose` adds correlated lifecycle events. JSON stdout contains only the report. Configuration values, server names, commands, absolute paths and exception text/tracebacks are excluded. Scope and catalog-relative source labels plus a one-based MCP entry index locate findings without disclosing those values.

## Initial checks and outcomes

| Rule | Check | Recommended action |
| --- | --- | --- |
| MCP-001 | Literal credentials in known MCP environment/header fields, credential arguments, URL user information or secret query fields | Use a supported secret reference/store and rotate credentials if shared or committed |
| MCP-002 | HTTP remote endpoint; loopback endpoints are excluded | Use authenticated HTTPS; endpoint authentication is not tested by this scan |
| MCP-003 (low, unreleased) | `url`/`serverUrl` endpoint other than loopback with no declared authentication (no header/env reference, credential command or literal) | Configure a referenced header/token, or confirm the client completes OAuth; OAuth and server-side access control are not visible in configuration |
| MCP-004 (medium, unreleased) | `npx`, `bunx`, `uvx` or `pipx` runs a package without an exact version (including `@latest`) | Pin a reviewed version; container image tags and lockfiles are not assessed |
| MCP-005 (medium, unreleased) | Launch through inline code: POSIX shell `-c` or `cmd /c` text that chains, pipes, redirects or substitutes; PowerShell `-Command`/`-EncodedCommand`; interpreter eval (`python -c`, `node -e`, `deno eval`, …) before any script operand. Plain wrappers such as `cmd /c npx pkg` are not flagged | Launch a reviewed executable or script file with explicit arguments |
| MCP-006 (high, unreleased) | Literal `NODE_TLS_REJECT_UNAUTHORIZED=0` or `PYTHONHTTPSVERIFY=0` in the entry `env`, or explicit insecure TLS options such as `--insecure` | Remove the override and trust the required CA through a supported bundle setting; inherited shell settings are not visible |
| AGENT-001 | Codex combines `danger-full-access` sandbox mode with `never` approval policy | Review sandbox/approval settings and runtime overrides |
| AGENT-002 | Claude Code default mode is `bypassPermissions` | Review the default permission mode and allowlist |

MCP-003 to MCP-006 skip disabled entries, Conduct-managed bridge entries and entries reported as invalid; environment references (`${VAR}`, `$VAR`, `%VAR%`) are not evaluated. Every MCP finding carries `mcp_server_id` (the matching `mcp_servers[].id`); MCP-003 to MCP-006 also carry `evidence` (fixed vocabulary only, for example `{"inline_code": "encoded_command"}` or `{"launcher": "npx", "package_version_pinned": false}`) and a `limitation`. Names, commands, arguments, hosts, paths and environment names or values are never included.

These are configuration checks, not a comprehensive vulnerability assessment. Disabled/shadowed references can still contain stored credentials; findings refer to the inspected source and do not imply that a reference is active. Profiles, runtime flags, nested project entries, effective tool permissions and actual enforcement remain unverified. No score or protection percentage is inferred.

Exit `0` means the inspected scan completed, including when findings exist. `--fail-on-findings` changes that to `1` for findings. `--fail-on low|medium|high` exits `1` only for findings at or above that severity (`--fail-on-findings` is equivalent to `--fail-on low`). `--ignore-rule RULE` (repeatable, e.g. `--ignore-rule MCP-004`) stops a rule from affecting the exit code; its findings are still reported. Exit `2` means coverage is partial/failed or arguments are invalid and takes precedence over findings. Inspect `status` and `issues`; an empty `findings` array is not evidence of a successful scan.

## Findings and assessment summary (unreleased)

Story: [E03-S04](https://github.com/sseshachala/conductai/issues/2695). Every finding, in every format, carries:

| Field | Meaning |
| --- | --- |
| `rule_id`, `rule_version`, `ruleset_version` | Stable rule ID, the rule's own revision (bumped when its logic changes) and the ruleset that produced it |
| `severity` | `high`, `medium` or `low`; informational, not an exploitability score |
| `confidence`, `confidence_basis` | One vocabulary for all rule families (below) |
| `evidence` | Fixed-vocabulary evidence only (MCP-003 to MCP-006); never names or values |
| `limitation` | What the rule cannot see; present on every finding |
| `fix` | Manual steps, a docs link, and an optional Guard command with its setup guide (`guard_docs_url`); `automatic` is always `false` |

| Confidence | Basis | Rules |
| --- | --- | --- |
| `high` | `declared_value`: a configuration field states the condition | MCP-002, MCP-004, AGENT-001, AGENT-002, PERM-001, PERM-002, PERM-003 |
| `medium` | `pattern_match`: field names, options or command shapes match a pattern | MCP-001, MCP-005, MCP-006 |
| `low` | `absence_of_evidence`: authentication is not declared, but OAuth may still apply | MCP-003 |
| `low` | `name_heuristic`: inferred from configured tool names only | PERM-004 |

`assessment` summarizes the scan without a score, rating or percentage: `coverage` (`complete`, `partial` or `failed`), `coverage_issues` (issue code → count), `not_assessed` (areas a configuration-only scan never covers: running processes and sessions, tools offered by servers, endpoint authentication, effective merged settings, installed enforcement), `finding_count`, `by_severity`, `by_confidence`, `by_rule`, and per-client `clients` entries with `coverage`, `finding_count`, `highest_severity` (`null` when none), `by_severity`, `conduct_entry_configured` (shape match only) and `protection_status: unverified`. Its `statement` says the result is not a certification and that no findings does not mean secure. A client is `partial` when one of its sources was rejected, unreadable or partly invalid, even when the scan has findings elsewhere.

**Formats.** `--format text` (default) adds an "Assessment summary" section and, per finding, the rule version, confidence and numbered manual fix. `--format markdown` prints a shareable report (summary, findings table, per-finding fixes, incomplete coverage, optional protection steps, limitations) built from the same allowlisted fields. `--format json` is the versioned machine-readable report. All three are sanitized identically. When a scan has no findings, the text and Markdown reports say whether coverage was complete, partial (some sources were not assessed and may contain risks) or failed (nothing was assessed); zero findings is never presented as a clean result for partial or failed coverage.

**Reproducible output.** The same configuration produces the same report in every format, apart from the random `scan_id` and the `started_at`/`completed_at` timestamps (and the matching Scan ID and Completed lines in text and Markdown). Ordering does not depend on Python hash randomization.

**JSON Schema.** The report contract is published as [`scan-report-v1.schema.json`](../../packages/conduct-cli/src/conduct_cli/local_scan/schemas/scan-report-v1.schema.json) (JSON Schema 2020-12), bundled in the package and printed by `conduct scan --schema`. The file name follows `schema_version`; changes within version 1 are additive, so validate with unknown properties allowed and keep `not_assessed`/`unknown` states explicit. Tests validate complete, partial, failed and clean reports against it and keep its enums in sync with the code.

## Fixing findings

`conduct scan` never applies a fix and never changes policy or configuration. Each finding's `fix.steps` are manual and end with rerunning `conduct scan`. For rules about agent approval and tool authority (AGENT-001, AGENT-002, PERM-001 to PERM-004), `fix.guard_command` names the supported Guard command for that client: `conduct guard tool setup --tool <client>`, or `conduct guard tool verify --tool <client>` when a Conduct-managed MCP entry is already configured. Guard setup is optional, needs sign-in and review, adds runtime policy checks and does not change the setting the finding names. Every finding with a Guard command also carries `fix.guard_docs_url`, a link to [Guarded setup and verification](guarded-setup-and-verification.md); both are `null` otherwise. Configuration hygiene rules (MCP-001 to MCP-006) are fixed in the file itself and carry no Guard command. After a manual fix, rerun `conduct scan`: the resolved finding disappears and `assessment.by_rule` changes accordingly.

| Rule | Manual fix |
| --- | --- |
| MCP-001 | Replace the literal with an environment reference or credential store supported by the client; rotate it if the file was shared, synced or committed |
| MCP-002 | Use the server's HTTPS endpoint; keep authentication in a header or token reference, not the URL |
| MCP-003 | Confirm the client completes OAuth for the server; otherwise configure a referenced header or token |
| MCP-004 | Pin an exact reviewed version (`name@1.2.3`, `name==1.2.3`) |
| MCP-005 | Move inline shell/interpreter code into a reviewed script or executable and point `command` at it |
| MCP-006 | Remove the verification override; trust the CA through a supported bundle setting |
| AGENT-001 | Set `sandbox_mode` to a restricted mode such as `workspace-write` and `approval_policy` to `on-request` or `untrusted` |
| AGENT-002 | Remove `permissions.defaultMode: bypassPermissions`; keep only needed tools in `permissions.allow` |
| PERM-001 | Replace the server-wide allow rule with specific tools; add ask/deny rules for tools that change data or run commands |
| PERM-002 | Replace the cross-server wildcard with named servers or tools |
| PERM-003 | Restore approval prompts, or restrict each MCP server to listed tools |
| PERM-004 | Move command, file-write and network tools to ask rules, or remove them from the allowlist |

## Report and identity boundary

Reports carry `schema_version`, `ruleset_version`, a random `scan_id`, timestamps, explicit scope/completeness, scan-scoped subjects, findings, safe issue codes, limitations, the assessment summary and protection guidance. Every subject has `protection_status: unverified`. `account_linked` is false and `installation_id` is null.

### Discovery evidence (unreleased)

Each reported subject keeps three kinds of evidence separate: configuration, installation and runtime.

**Configuration.** `configuration_status` is `detected`, `root_only` or `incomplete`. A tool directory alone is `root_only`; a parsed configuration is `detected`; a rejected, partial, invalid or unreadable selected source makes the subject `incomplete` and the scan `partial`. Per-source `configuration_sources` carry only catalog-relative labels, scope and a status:

| Source status | Meaning |
| --- | --- |
| `missing` | Optional file absent; not a claim that the client is uninstalled |
| `parsed` | Read and assessed |
| `partial` | Read, but some MCP entries were invalid or over the per-source bound |
| `invalid` | Malformed JSON/TOML, non-UTF-8, non-object, oversized, or an invalid server map |
| `unreadable` | Access failure such as permission denied or a broken link |
| `outside_scope` | Resolved outside the tool home or selected project; not read |

**Homes.** `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `COPILOT_HOME` replace the default home when set to a non-blank value; a blank value falls back to the default rather than the current directory. `home_location` is `default` or `environment`, and `home_variable` names the variable, never its path value.

**Installation.** `surfaces` lists each catalog client surface for the subject. The surface id (`claude-code`, `codex-cli`, `codex-desktop`, `cursor`, `windsurf`, `copilot-cli`) is the stable, non-identifying runtime key: it is the same on every machine and carries no path, user or device data. `installation_status` is `found`, `not_found` or `not_assessed`, based only on executable presence on `PATH` (`claude`, `codex`, `cursor`, `windsurf`, `copilot`) and, on macOS, `Codex.app`, `Cursor.app` or `Windsurf.app` in `/Applications` or `~/Applications`. Nothing is executed or opened, and no path is reported. Codex CLI and Desktop share one configuration subject, but each surface has its own installation evidence; the shared configuration is never attributed to either one. A probe that cannot run is `not_assessed`, not `not_found`. An installed client without a configuration home is not reported as a subject.

**Runtime and version.** `runtime_status`, `version_status` and `effective_configuration_status` remain `not_assessed`. The scanner never runs a binary to read its version and never enumerates processes.

**Precedence.** `documented_precedence` lists the vendor-documented MCP scope order, highest first (for example `project > user > legacy-user` for Claude Code). `cross_scope_duplicate_server_count` counts MCP names defined in more than one inspected scope, without reporting the names. Neither field is the client's effective merged configuration: project trust, runtime flags and Claude Code local-scope entries in `~/.claude.json` are not assessed.

**Authorization.** A server labelled `conduct` or any other name never changes `protection_status`, which is always `unverified`. Installation presence does not imply configuration, a running session or enforcement.

| Client | Platforms | Homes | Scopes read |
| --- | --- | --- | --- |
| Claude Code | macOS, Linux, Windows | `~/.claude` or `CLAUDE_CONFIG_DIR` | `settings.json` (legacy-user), sibling `.json` (user), `.mcp.json` (project) |
| Codex CLI / Desktop | macOS, Linux, Windows | `~/.codex` or `CODEX_HOME` | `config.toml` (user), `.codex/config.toml` (project) |
| Cursor | macOS, Linux, Windows | `~/.cursor` | `mcp.json` (user), `.cursor/mcp.json` (project) |
| Windsurf | macOS, Linux, Windows | `~/.codeium/windsurf` | `mcp_config.json` (user) |
| Copilot CLI | macOS, Linux, Windows | `~/.copilot` or `COPILOT_HOME` | `mcp-config.json` (user) |

Other operating systems produce `unsupported_platform` and partial coverage without parsing. Client versions are not assessed, so no version is claimed as supported or unsupported.

### MCP server inventory (unreleased)

Story: [E03-S03](https://github.com/sseshachala/conductai/issues/2692). `mcp_servers` lists one record per configured MCP reference, per client, scope and source, in source order. It is built from the files already read above: no server is launched, no endpoint is contacted and nothing is resolved on `PATH`. The text report prints one line per record under "MCP server inventory".

Server names, commands, arguments, hostnames, paths, environment/header names and all values are withheld. Records carry shape and evidence kinds only:

| Field | Meaning |
| --- | --- |
| `id` | Stable pseudonymous digest of client, scope, source label and server name (`mcp-…`). Same configuration gives the same ID across scans. |
| `reference_group` | Digest of client and server name; equal across scopes that define the same name. |
| `subject_id`, `framework`, `source`, `scope`, `server_index` | Locate the entry; `server_index` matches the one-based index on findings. |
| `evidence_status` | `observed_from_config`, or `invalid_entry` when the entry could not be assessed (also reported in `issues`). |
| `transport`, `transport_evidence` | `stdio`, `http` (including streamable HTTP), `sse` or `unknown`; `declared` from `type`, or `inferred` from `command`/`url`. |
| `launcher`, `command_location`, `argument_count`, `package_version_pinned` | Well-known launcher name only (`npx`, `uvx`, `node`, `python`, `docker`, …; any other executable is `null`); location is `bare`, `absolute`, `relative` or `home`. Windows drive, UNC and `.exe`/`.cmd`/`.bat`/`.ps1` forms are recognised. Pinning is reported for package launchers (`npx`, `bunx`, `uvx`, `pipx`). |
| `endpoints` | Per URL (field or bridge argument): scheme, `host_kind` (`loopback`, `private_address`, `public_address`, `dns_name`), and whether a port, path, query or user information is present. |
| `auth_evidence` | Kinds only: `env_reference`, `header_reference`, `credential_command`, `inline_literal` (the MCP-001 condition) or `none_declared`. Runtime OAuth is not assessed. |
| `tool_permissions` | Declared tool permission settings: `status` `declared`, `not_declared` or `not_assessed`; `source` `server_entry` or `client_settings`; `allowed_tools`, `denied_tools`, `ask_tools`; `allows_all_tools` when an allow list exists. Tool names that look like credentials or paths are `redacted`. |
| `tools_status`, `runtime_status` | Always `not_assessed`: the tools a server offers and whether it runs are never queried or guessed. |
| `disabled`, `disabled_source` | `entry` (`disabled: true` / `enabled = false`) or `client_settings` (Claude Code `disabledMcpjsonServers` for project servers). |
| `overridden_by_scope` | The documented higher-precedence scope that defines the same name; documentation, not the client's verified merge. |
| `conduct_managed` | Structural match for the Conduct-managed MCP bridge entry. It is not protection evidence. |

Declared tool permission sources by client:

| Client | Fields read | Without them |
| --- | --- | --- |
| Codex | `enabled_tools`, `disabled_tools` in the server entry | `not_declared` |
| Copilot CLI | `tools` in the server entry (`["*"]` allows all) | `not_declared` |
| Windsurf | `disabledTools` in the server entry | `not_declared` |
| Claude Code | `permissions.allow/deny/ask` rules `mcp__<server>` / `mcp__<server>__<tool>` in user `settings.json` | `not_assessed` (project, local and managed settings are not read) |
| Cursor | none in the entry format | `not_assessed` |

Malformed tool lists or entries produce `invalid_entry`, an `invalid_server_entry` issue and a `partial` source; they never become a clean record. Limits: `~/.claude.json` per-project (local-scope) servers, Claude Code project approval stored outside `settings.json`, managed/enterprise settings, profiles and runtime flags are not read.

Subject IDs (`agent-N`) remain scan-scoped references and are not installation identities. These evidence fields are additive; consumers must ignore unknown fields and preserve explicit unknown/not-assessed states. Durable, consent-bound installation identity remains with the opt-in sync story ([E03-S05](https://github.com/sseshachala/conductai/issues/2697)).

### Tool permissions and excessive authority (unreleased)

Story: [E04-S02](https://github.com/sseshachala/conductai/issues/2694). `tool_authority` explains, from configuration alone, how much MCP tool authority each client declares, what was inferred and what is unknown. It is built from the parsed documents and `mcp_servers` above: servers are never started, tools are never listed and descriptions are never read. Output is enums, counts and `mcp_servers` IDs only, never server names, tool names, paths or values. The text report adds a "Tool authority" section: one line per client, plus one line per server that triggered a rule.

| Rule | Severity | Check (declared configuration) | Confidence |
| --- | --- | --- | --- |
| PERM-001 | medium | A Claude Code `settings.json` allow rule pre-approves every tool of a server (`mcp__<server>` or `mcp__<server>__*`) with no deny or ask rule for that server | declared |
| PERM-002 | medium | A Claude Code allow rule names no single server (`mcp__*`, `mcp__*__<tool>`, `mcp__`); whether the client honors it is not verified | declared |
| PERM-003 | high | Client auto-approval (Claude Code `defaultMode: bypassPermissions`, Codex `approval_policy = "never"`) combined with a cross-server wildcard or an effective server that exposes all tools (`*`, or no allowlist in Codex, Copilot CLI or Windsurf) | declared |
| PERM-004 | medium | Tools that run without approval have names matching command execution, filesystem write or network access patterns | name heuristic |

Severity is informational about declared authority; it is not an exploitability score. Disabled servers and references a documented higher-precedence scope redefines are `not_effective` and raise no rule, so a server defined in two scopes is counted once.

**Grants.** Claude Code allow rules are `pre_approved` (the tool runs without a prompt). Server-entry lists (Codex `enabled_tools`, Copilot CLI `tools`, Windsurf `disabledTools`) are `exposed`: the agent can see the tool, and approval is decided by the client. A wildcard exposure alone, such as the common Copilot CLI `tools: ["*"]`, is reported as `not_restricted` rather than a finding; it becomes PERM-003 only with a declared auto-approval mode.

**Unknowns.** `not_assessed` permissions (Cursor, or Claude Code servers without a matching rule in user `settings.json`) are `assessment: unknown`. They are never counted as all-tools or as scoped, and they never trigger or suppress a rule; Claude Code bypass mode with only unknown servers is reported by AGENT-002 and an `unknown` authority level. Invalid entries and unrecognised approval modes (`approval_mode: not_assessed`) are also explicit unknowns. Every server carries `tools_offered_not_assessed`; Claude Code carries `other_settings_scopes_not_read` because project, local and managed settings are not read.

**Heuristic categories.** Tool names are split on separators and camelCase. `command_execution` needs a shell token (`shell`, `bash`, `sh`, `zsh`, `powershell`, `pwsh`, `cmd`, `terminal`, `subprocess`, `spawn`) or an exec/run/eval verb with a command/script/code/process object; `filesystem_write` needs a write verb with a file/directory/path object, or `mkdir`, `rmdir`, `unlink`, `chmod`, `chown`; `network_access` needs `curl`, `wget`, `http(s)`, `url`, `webhook`, `download`, `upload`, `navigate`, or `fetch` alone or with a web/url/page object. Names such as `read_file`, `create_pull_request`, `fetch_issue` and `execute_sql` are not classified. Wildcards and `redacted` names are never classified. Only categories, never names, are reported, with `category_confidence: name_heuristic`, and `unclassified_allowed_count` shows what the heuristic could not label. A tool's real behavior is not verified.

| Server field | Meaning |
| --- | --- |
| `server_id` | Joins to `mcp_servers[].id` |
| `assessment` | `assessed`, `unknown` or `not_effective` |
| `grant`, `tool_scope` | `pre_approved`/`exposed`/`not_assessed`; `all_tools`, `listed_tools`, `no_allowlist` or `not_assessed` |
| `allowed_count`, `denied_count`, `ask_count` | Declared counts (`ask_count` only where the client has ask rules) |
| `runs_without_approval` | `true` when a declared allow or auto-approval mode lets at least one tool run unprompted, `false` when the client declares prompts, otherwise `null` |
| `high_risk_categories`, `category_confidence`, `unclassified_allowed_count` | Heuristic categories of tools that run without approval |
| `controls` | Benign controls observed: `listed_allowlist`, `deny_rules`, `ask_rules`, `disabled`, `documented_override` (configuration only, not verified enforcement) |
| `unknowns`, `recommendations`, `rule_ids` | Explicit unknown coverage, least-privilege recommendation codes and triggered PERM rules |

Per client: `authority_level` (`excessive`, `broad`, `not_restricted`, `unknown`, `scoped`, `no_effective_servers`), `approval_mode` (`auto_approve`, `prompts`, `not_declared`, `not_assessed`) with `approval_mode_confidence`, `cross_server_wildcard_allow`, server counts, `high_risk_categories_without_approval`, `unknowns`, `recommendations` and `rule_ids`.

Not covered: the tools a server actually offers, tool schemas and descriptions, OAuth scopes, runtime flags (`--dangerously-skip-permissions`, Codex `--full-auto`, Copilot CLI `--allow-all-tools`), Codex profiles, Claude Code project/local/managed settings and effective merged permissions. Deeper inspection that connects to or runs a server needs separate authorization and is not part of `conduct scan`.

The command does not read Conduct login state, derive a fingerprint, generate a persistent installation ID, save scan history or upload data. A new random scan ID is generated each time; it cannot correlate a person across machines. A user can explicitly save JSON through shell redirection. Local reports remain user-controlled files and are not promoted to authoritative server evidence.

## Connecting a user later

The intended association is **user → workspace membership → installation → scans**. One user can use multiple machines and belong to multiple workspaces. An installation is not a human identity, and possessing a local scan ID is not authorization.

The implemented report offers these existing commands as a separate, optional handoff:

```sh
conduct login --no-sync
conduct switch
conduct guard sync --dry-run
```

Login opens the existing browser authentication flow and saves account/workspace credentials. `--no-sync` skips automatic hook setup. Review or explicitly switch workspace before setup. The policy preview uses the network. Tool-specific setup commands are printed only for detected supported tools; running them is a separate deliberate action that changes configuration. Connectivity/configuration verification does not establish that a forbidden action was prevented.

**Not implemented by this slice:** automatic report adoption, authenticated report upload, durable installation-to-user linking for these anonymous reports, cross-machine history, consent UI and a real installed-enforcement challenge. Login alone does not upload or attach the anonymous report. Existing authenticated discovery is a different flow.

The next account-sync slice must:

1. Authenticate through existing resource-level identity/RBAC and require explicit workspace selection and membership.
2. Explain what sanitized metadata will leave the machine and obtain explicit sync consent separately from account creation or protection setup.
3. Create/reuse a random installation identifier in approved local state only after that choice. Associate it server-side with the authenticated user and workspace; use existing installation models where compatible, without path/hostname/MAC fingerprinting.
4. Validate a versioned allowlisted report at ingestion, use idempotency, preserve provenance/freshness, and treat client findings as reported/unverified evidence. A client cannot assert protection or another user's ownership.
5. Preserve opt-out, revocation, retention/deletion and cross-tenant denial. A declined login or unavailable cloud must leave local scanning usable.
6. Add the real UI/CLI-to-service acceptance journey before advertising saved cloud history or verified protection.

### Opt-in inventory sync (`conduct scan sync`, #2697)

`conduct scan sync` is a separate command; plain `conduct scan` never imports it (the offline entry-point test fails if it does). It does not upload the scan report. It sends the existing discovery inventory (`guard_commands/inventory.collect`) after a client-side allowlist (`scan_sync/payload.py`), and the server applies its own allowlist (`discovery_inventory.clean_evidence`).

| Requirement above | Status |
|---|---|
| 1. Authenticated, selected workspace | Implemented: needs `conduct login` credentials and a selected workspace; ingest uses the existing hook/CLI auth; deletion uses `require_permission("guard.activity.view_own")`. |
| 2. Disclosure and separate consent | Implemented: field list printed before the first upload, `--preview` prints the payload, agreement recorded per workspace and per field-list version in `~/.conduct/scan-sync.json`. |
| 3. Random installation identifier | Partial: reuses the random `discovery-device-id` and hashed installation IDs. The server does not yet link a device to the uploading user. |
| 4. Allowlist, idempotency, freshness | Implemented: upsert keyed by workspace, device and installation; client `sync_id` makes a retried upload return the stored scan; drift counts stored with each scan; stale after 24 hours. Client findings stay reported evidence. |
| 5. Opt-out, retention, deletion, tenant denial | Implemented: `--stop` withdraws locally, `--forget` deletes the device's findings and scans in the workspace (a content-free tombstone remains in scan history), and device-linked rows with no update for 90 days are pruned on the workspace's next ingest. Workspaces that never ingest again keep data until a scheduled sweep exists (not yet built). |
| 6. Real acceptance journey | Remaining: needs a run against a deployed API with a real account on each supported client. |

Continuous monitoring reuses `conduct guard watch`; the daemon re-reads login and consent on every cycle, so a workspace switch or `--stop` halts uploads without restarting it.

See the [FY27 initiative](https://github.com/sseshachala/conductai/issues/2668) for the complete journey/backlog and the existing [contribution guide](../../CONTRIBUTING.md) and [agent guidance](../../AGENTS.md) for implementation conventions.

## Release operation

### Conduct-owned credential findings

Version 0.16.1 adds `conduct mcp harden` (preview) and `conduct mcp harden --apply` for legacy Conduct-owned entries. The migration removes redundant tokens from MCP configuration and keeps the existing owner-private Conduct sign-in store. A pinned MCP bridge invokes a destination-bound credential command at startup and after a 401, so token rotation no longer requires another inline configuration copy. Native OAuth and unrelated/custom entries remain untouched. It uses no network and does not change hooks or policies.

Restart/reconnect affected clients after applying migration; running bridge processes retain their old in-memory credentials until then. A clean scan confirms the inspected configuration only. It does not prove installed enforcement, erase shell/process history, remove arbitrary backups or establish encrypted credential storage. Secret bytes remain only in the pre-existing sign-in store and the authenticated runtime protocol; credential-command output is captured by the bridge rather than logged.

### Publishing and recovery

The CLI release workflow uses Ubuntu 24.04 for its Python 3.9/3.11/3.12 gate. Floating Ubuntu images can drop older Python distributions before the CLI's declared support window changes.

Tag pushes use the triggering commit. If a release stops before publication, an authorised maintainer can dispatch `publish-cli.yml` from main with `release_tag` set to an existing tag such as `cli/v0.16.0`. The workflow resolves that tag once, pins tests/builds to the resolved commit, checks package/tag version agreement, and runs all release gates before OIDC upload. Preserve existing tags and never reuse an already published PyPI version.
