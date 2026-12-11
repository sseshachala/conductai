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
```

No account, API token, workspace or environment override is required. Use `conduct scan` directly; authenticated global options such as `--server` and `--token` are rejected for this command. Normal package installation may need network access; the scan itself does not.

The scanner reuses the bundled tool adapters and bounded JSON/TOML reader. It inspects supported configuration for Claude Code, Codex, Cursor, Windsurf and Copilot CLI. It does not enumerate processes, execute configured commands, query MCP servers or call an inference provider. Project configuration is included only with explicit `--project`, without recursion. Missing selected projects, unreadable/malformed/oversized files, invalid server maps and rejected path escapes produce incomplete coverage.

Existing startup, auto-update, environment migration and authenticated telemetry are loaded only for other CLI commands. Scan diagnostics are allowlisted structured metadata on stderr; `--verbose` adds correlated lifecycle events. JSON stdout contains only the report. Configuration values, server names, commands, absolute paths and exception text/tracebacks are excluded. Scope and catalog-relative source labels plus a one-based MCP entry index locate findings without disclosing those values.

## Initial checks and outcomes

| Rule | Check | Recommended action |
| --- | --- | --- |
| MCP-001 | Literal credentials in known MCP environment/header fields, credential arguments, URL user information or secret query fields | Use a supported secret reference/store and rotate credentials if shared or committed |
| MCP-002 | HTTP remote endpoint; loopback endpoints are excluded | Use authenticated HTTPS; endpoint authentication is not tested by this scan |
| AGENT-001 | Codex combines `danger-full-access` sandbox mode with `never` approval policy | Review sandbox/approval settings and runtime overrides |
| AGENT-002 | Claude Code default mode is `bypassPermissions` | Review the default permission mode and allowlist |

These are configuration checks, not a comprehensive vulnerability assessment. Disabled/shadowed references can still contain stored credentials; findings refer to the inspected source and do not imply that a reference is active. Profiles, runtime flags, nested project entries, effective tool permissions and actual enforcement remain unverified. No score or protection percentage is inferred.

Exit `0` means the inspected scan completed, including when findings exist. `--fail-on-findings` changes that to `1` for findings. Exit `2` means coverage is partial/failed or arguments are invalid and takes precedence over findings. Inspect `status` and `issues`; an empty `findings` array is not evidence of a successful scan.

## Report and identity boundary

Reports carry `schema_version`, `ruleset_version`, a random `scan_id`, timestamps, explicit scope/completeness, scan-scoped subjects, findings, safe issue codes, limitations and protection guidance. Every subject has `protection_status: unverified`. `account_linked` is false and `installation_id` is null.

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

Other operating systems produce `unsupported_platform` and partial coverage without parsing. Client versions are not assessed, so no version is claimed as supported or unsupported.

Subject IDs (`agent-N`) remain scan-scoped references and are not installation identities. These evidence fields are additive; consumers must ignore unknown fields and preserve explicit unknown/not-assessed states. Durable, consent-bound installation identity remains with the opt-in sync story ([E03-S05](https://github.com/sseshachala/conductai/issues/2697)).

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

See the [FY27 initiative](https://github.com/sseshachala/conductai/issues/2668) for the complete journey/backlog and the existing [contribution guide](../../CONTRIBUTING.md) and [agent guidance](../../AGENTS.md) for implementation conventions.

## Release operation

### Conduct-owned credential findings

Version 0.16.1 adds `conduct mcp harden` (preview) and `conduct mcp harden --apply` for legacy Conduct-owned entries. The migration removes redundant tokens from MCP configuration and keeps the existing owner-private Conduct sign-in store. A pinned MCP bridge invokes a destination-bound credential command at startup and after a 401, so token rotation no longer requires another inline configuration copy. Native OAuth and unrelated/custom entries remain untouched. It uses no network and does not change hooks or policies.

Restart/reconnect affected clients after applying migration; running bridge processes retain their old in-memory credentials until then. A clean scan confirms the inspected configuration only. It does not prove installed enforcement, erase shell/process history, remove arbitrary backups or establish encrypted credential storage. Secret bytes remain only in the pre-existing sign-in store and the authenticated runtime protocol; credential-command output is captured by the bridge rather than logged.

### Publishing and recovery

The CLI release workflow uses Ubuntu 24.04 for its Python 3.9/3.11/3.12 gate. Floating Ubuntu images can drop older Python distributions before the CLI's declared support window changes.

Tag pushes use the triggering commit. If a release stops before publication, an authorised maintainer can dispatch `publish-cli.yml` from main with `release_tag` set to an existing tag such as `cli/v0.16.0`. The workflow resolves that tag once, pins tests/builds to the resolved commit, checks package/tag version agreement, and runs all release gates before OIDC upload. Preserve existing tags and never reuse an already published PyPI version.
