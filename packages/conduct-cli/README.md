<!-- mcp-name: io.github.sseshachala/conduct-cli -->
# conduct-cli

Official CLI for [Conduct AI](https://conductai.ai) — install AI agents, manage projects, run end-to-end tests, and enforce team AI policies with ConductGuard.

Runs on Linux, macOS, and Windows. Python 3.9 or later (CI tests 3.9, 3.11 and 3.12).

**New here?** Start with the [five-minute quickstart](https://github.com/sseshachala/conductai/blob/main/docs/quickstart.md). Per-client guides: [Claude Code, Codex, Cursor and other MCP clients](https://github.com/sseshachala/conductai/blob/main/docs/integrations/README.md). Upgrade and removal: [Install, upgrade and remove](https://github.com/sseshachala/conductai/blob/main/docs/install.md). Problems: [Troubleshooting](https://github.com/sseshachala/conductai/blob/main/docs/troubleshooting.md).

![Conduct CLI demo — whoami, switch workspaces with Guard policy sync, and run an agent](assets/conduct-cli-demo.gif)

## Install

```bash
pip install conduct-cli
pip show conduct-cli | head -2   # installed version; there is no `conduct --version`
```

## Scan locally without an account

Available in conduct-cli 0.16.0 and later. Upgrade the installed CLI first:

```bash
python -m pip install --upgrade conduct-cli
```

```bash
conduct scan
conduct scan --format json
conduct scan --project /path/to/project --fail-on-findings
conduct scan --format markdown > scan-report.md   # shareable report (0.19.0+)
```

The command reads supported Claude Code, Codex, Cursor, Windsurf and Copilot CLI configuration. It checks inline MCP credentials, remote HTTP endpoints and selected approval/sandbox settings, then gives manual fixes and optional protection commands. Since 0.19.0, each finding also shows its rule version, confidence and limits, and the report starts with an assessment summary (no score); `conduct scan --schema` prints the versioned JSON Schema. It makes no network requests, reads no Conduct account credentials, runs no configured MCP commands and creates no persistent device identity. Existing configuration is unchanged.

Unreadable or invalid configuration coverage is explicit. Exit codes: `0` scan completed, `1` findings with `--fail-on-findings`, `2` incomplete/failed scan or invalid arguments. A completed scan with no findings does not establish security or runtime protection.

The report stays anonymous and local, including on a machine already signed in. Optional `conduct login --no-sync` connects an account separately; this scan does not upload or attach its report. See the [local scan and account handoff](https://github.com/sseshachala/conductai/blob/main/docs/reference/local-scan.md) for the implemented boundary and remaining account-sync work.

### Optional dashboard sync (opt-in)

`conduct scan` never uploads. To send this machine's configuration metadata to the Discovery page of your selected workspace, opt in separately:

```bash
conduct scan sync --preview   # list the exact fields and print the payload; sends nothing
conduct scan sync             # asks for agreement once per workspace (or pass --yes), then syncs
conduct scan sync --monitor   # sync now, then every 15 minutes in the background
conduct scan sync --status    # consent, workspace, freshness, last drift; sends nothing
conduct scan sync --stop      # withdraw consent and stop monitoring; sends nothing
conduct scan sync --forget    # withdraw, stop and delete this machine's data from the workspace
```

Only sanitized inventory fields are sent: a random device ID, hashed installation IDs, tool names, detection type, evidence signals, true/false configuration flags, MCP entry shape (hashed ID, label, scope, transport) and drift counts. File contents, paths, command lines, environment values, URLs, tokens and the scan report itself stay local. Requests retry at most 3 times with backoff; a failed sync is recorded and the next one catches up. Agreement covers one workspace: after `conduct switch`, sync stops until you agree again. Data that stops updating is marked stale after 24 hours and removed after 90 days. `conduct guard watch` uses the same consent. Synced data is configuration observed, not proof of enforcement.

## Quick start with an account

If an older Conduct setup copied tokens into MCP configuration, upgrade to 0.16.1 or later and migrate those entries:

```bash
conduct mcp harden
conduct mcp harden --apply
```

Preview is the default. Migration is local, preserves unrelated integrations and native OAuth, and loads authentication from the existing private Conduct credential store when MCP connects. Restart/reconnect affected clients after applying it. Existing running connections keep their current credentials until restarted.

```bash
# Authenticate (one-time; opens a browser and then runs `conduct guard sync`)
conduct login
# or, without a browser and without changing any AI tool:
conduct login --no-sync --token <your-agent-token>
conduct switch                      # list workspaces; `conduct switch "<name>"` to select

# Browse available agents
conduct playbooks

# Create a project and install all agents in one shot
conduct install-all --project DevOps --repo owner/repo

# List installed agents
conduct agents

# Run a test trigger on any agent
conduct test "Incident Responder"
conduct test --all
```

## Commands

| Command | Description |
|---------|-------------|
| `conduct scan` | Account-free local findings and explicit protection guidance; no network or configuration changes |
| `conduct scan sync` | Opt-in upload of sanitized configuration metadata to the selected workspace, with monitoring, stop and forget |
| `conduct login [--no-sync] [--token T] [--server URL]` | Sign in and save connection config to `~/.conduct/config.json`; runs `conduct guard sync` unless `--no-sync` |
| `conduct switch [name]` | List workspaces or select one |
| `conduct guard tool setup\|verify\|disable\|remove --tool T` | Reviewed per-client setup (`--dry-run`), harmless enforcement verification, safe removal |
| `conduct mcp harden [--apply]` | Migrate old MCP entries that contain inline Conduct tokens |
| `conduct projects` | List all projects |
| `conduct create project <name>` | Create a project |
| `conduct delete project <name>` | Delete a project and all its agents |
| `conduct reset project <name>` | Delete all agents in a project (clean slate) |
| `conduct playbooks` | Browse available playbooks |
| `conduct playbooks <slug>` | Show required inputs for a playbook |
| `conduct install <slug>` | Install one agent from a playbook |
| `conduct install-all` | Install all marketplace playbooks into a project |
| `conduct agents` | List all installed agents |
| `conduct test <name>` | Fire test trigger on an agent and stream results |
| `conduct test --all` | Test every playbook-based agent |

## Authentication

Generate an agent token from **Settings → Agents → Issue token** in the Conduct AI dashboard. Tokens start with `cond_agt_` and are stored as SHA-256 hashes — the plaintext is shown only once.

```bash
conduct login --token <your-agent-token>
```

## Install all agents

```bash
# Installs all marketplace playbooks into a project, pointed at your GitHub repo
conduct install-all --project DevOps --repo myorg/myrepo
```

If the project doesn't exist it's created automatically. Use `--input key=value` to override any playbook input.

## Test agents

```bash
# Test a single agent (fires synthetic test payload, streams run events)
conduct test "Autopilot Quick"

# Test all playbook-based agents in sequence
conduct test --all
```

Exit code is `0` if all pass, `1` if any fail — works in CI.

---

## ConductGuard

ConductGuard is AI tool fleet management — your security team sets policies once and they're enforced automatically across every developer's Claude Code, Cursor, and Windsurf session.

### How it works

```
Admin configures policies and budgets in the Guard dashboard
    └─ developers are workspace members automatically — no invite step needed

Developer runs: conduct guard sync
    ├─ pulls latest policy to ~/.conduct/policy.json
    ├─ writes PreToolUse hook → ~/.conduct/hook.py
    ├─ registers hooks → ~/.claude/settings.json, ~/.codex/hooks.json, ...
    └─ registers the `conduct` MCP entry (npx mcp-remote bridge) → ~/.claude.json, ~/.codex/config.toml, ...

Every Claude Code tool call:
    ├─ PreToolUse hook fires (hook.py) → checks policy → block / warn / audit
    └─ Event posted async to ConductGuard API → visible in Activity feed
```

### Developer setup

```bash
pip install conduct-cli

# Authenticate (already done if you use Conduct)
conduct login --no-sync

# Either configure one client at a time, with a preview first …
conduct guard tool setup --tool claude-code --dry-run
conduct guard tool setup --tool claude-code
# … or sync every detected client: installs hooks + MCP, pulls policies
conduct guard sync

# After restarting the client, prove enforcement with a harmless canary
conduct guard tool verify --tool claude-code
```

Configuration alone is not protection: only `verify` reporting `Verified: yes` shows the installed hook enforced a policy. See [Guarded setup and verification](https://github.com/sseshachala/conductai/blob/main/docs/reference/guarded-setup-and-verification.md).

### Guard commands

| Command | Description |
|---------|-------------|
| `conduct guard sync` | Pull latest policy, write hook to `~/.conduct/hook.py`, register hook + MCP |
| `conduct guard tool setup --tool T [--dry-run]` | Configure one client (claude-code, codex, cursor, windsurf, copilot-cli); backups in `~/.conduct/backups/` |
| `conduct guard tool verify --tool T [--json] [--strict]` | Report configured / observed / verified using a harmless allow/block canary |
| `conduct guard tool remove --tool T [--dry-run]` | Remove Conduct-owned entries for one client and stop automatic reinstallation |
| `conduct guard status` | Show today's spend, session count, and violations |
| `conduct guard audit [--since 7d]` | Print recent guard events in a table |
| `conduct verify [--evidence FILE] [--strict] [--format json]` | Map guard events to OWASP Agentic Top 10; exit 1 in CI if blocked events (--strict) |
| `conduct guard discover` | Discover installation/configuration evidence and attempt workspace synchronization; configuration is not proof of protection |

### Advisory mode

When advisory mode is enabled by your security admin, all policy violations are logged as "audited" instead of blocked — the developer sees a note but the tool call proceeds. The hook still posts every event to the audit log.

To check if advisory mode is active:
```bash
conduct guard sync   # shows "· advisory" badge if active
conduct guard status
```

### conduct verify

```bash
# Map last 24h of guard events to OWASP Agentic Top 10
conduct verify

# Use a saved evidence file
conduct verify --evidence ./conduct-evidence.json

# CI mode — exit 1 if any blocked events
conduct verify --strict

# JSON output for downstream tooling
conduct verify --format json
```

OWASP mapping: `no-rm-rf` → A04 Excessive Agency, `no-sudo` → A09 Privilege Escalation, `policy_signature_invalid` → A07 Insufficient Monitoring, etc. All 10 categories covered.

### How the PreToolUse hook works

When you run `conduct guard sync`, the CLI writes a Python script to `~/.conduct/hook.py` and registers it as a `PreToolUse` hook in `~/.claude/settings.json`. `<python>` is the interpreter that runs `conduct` (`conduct guard tool setup` registers `<python> -m conduct_cli.hooks.pretooluse` instead, with a 300-second timeout for approval waits):

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": ".*",
        "hooks": [{ "type": "command", "command": "<python> ~/.conduct/hook.py" }]
      }
    ]
  }
}
```

Before every tool call, Claude Code runs the hook. The hook:

1. Reads `tool_name` and `tool_input` from stdin (JSON)
2. Loads `~/.conduct/policy.json` (the team ruleset)
3. Matches the call against each rule (`match_tool`, `match_pattern`, `match_path_pattern`)
4. Takes the rule's action:
   - `block` — prints the policy message, exits with code `2` (Claude Code aborts the tool call)
   - `warn` — prints the message, exits `0` (tool call proceeds, developer is notified)
   - `audit` — posts an event silently, exits `0`
5. Posts an audit event to `POST /guard/events` asynchronously (fire-and-forget, never slows the tool call)

### How the Conduct MCP entry works

`conduct guard sync` and `conduct guard tool setup` register one MCP server
named `conduct` in each configured client (for Claude Code, in `~/.claude.json`):

```json
{
  "mcpServers": {
    "conduct": {
      "command": "npx",
      "args": ["-y", "mcp-remote@0.18.1", "https://gateway.conductai.ai/mcp",
               "--header-command", "<python> -E -m conduct_cli.mcp_headers",
               "--no-oauth", "--silent"]
    }
  }
}
```

The client starts the `mcp-remote` stdio bridge (Node.js 18+), which connects to
the hosted Conduct MCP server (self-hosted: your API origin plus `/mcp`). No
token is stored in the client configuration: the bridge runs the header command
on connect, and it reads the current sign-in from `~/.conduct/config.json`. The
older `conduct-mcp` and `conductguard-mcp` commands were retired and are no
longer installed. Old entries that still embed a token can be migrated with
`conduct mcp harden --apply`.

The server exposes Conduct tools, including `guard_check` (would this tool call
be blocked?), `guard_status` and `guard_sync`, so an agent can check policy
before it acts:

```
guard_check(tool_name="bash", tool_input={"command": "curl http://internal-api/secrets"})
→ BLOCKED — External network calls to internal endpoints are not permitted. [rule: no-internal-curl]
```

### Policy file format

Policy is stored at `~/.conduct/policy.json` and synced from the server:

```json
{
  "team_id": "uuid",
  "version": "2026-05-31T14:22:00Z",
  "rules": [
    {
      "rule_id": "no-rm-rf",
      "match_tool": "bash",
      "match_pattern": "rm\\s+-rf",
      "match_path_pattern": null,
      "action": "block",
      "message": "Recursive deletes are not permitted. Use trash or targeted rm."
    },
    {
      "rule_id": "audit-prod-writes",
      "match_tool": "edit,write",
      "match_path_pattern": "/prod/",
      "match_pattern": null,
      "action": "warn",
      "message": "Writing to prod directory — make sure this is intentional."
    }
  ]
}
```

### Keeping policy up to date

Run `conduct guard sync` after your security team updates rules in the ConductGuard dashboard. The sync command pulls the latest policy, rewrites the hook, and re-registers the MCP entry in any newly detected AI tool configs.

Sync also migrates the Codex Conduct provider to `CONDUCT_GATEWAY_TOKEN`, separate
from provider-specific `OPENAI_API_KEY` overrides. The managed shell environment
refreshes this credential on every sync. On macOS, sync also updates the current
login session's app-launch environment for newly launched desktop apps. Run sync
again after a new macOS login before opening Codex from the Dock.

Fully quit and reopen Codex after syncing. For terminal launches, open a new shell
or source `~/.conduct/env` first (`~/.conduct/env.ps1` in PowerShell). Sync cannot
change the environment of an already-running process. `--no-codex-proxy` leaves
the Codex provider and desktop launch environment unchanged. This is client
configuration, not protection against a user deliberately bypassing the Gateway.

### Reported Model Usage

After upgrading the CLI, run `conduct guard sync` and restart Claude Code,
Codex, and Copilot CLI so their hook registrations are reloaded. Upgrading the
package alone does not update already-installed hooks.

Flight Recorder records available model usage in separate `session_usage`
events, not on every Bash/Edit/Read action. Codex cumulative counters and Claude
message usage are collected incrementally and deduplicated; cache and reasoning
tokens are counted once. Copilot reports persisted shutdown counters, so current
session tokens may remain unavailable until shutdown. Missing telemetry is not
zero, and these reports are not Gateway receipts or provider invoices.

The first collection establishes a baseline rather than importing historical
usage into the active workspace. Start/stop/end hooks and later tool actions
recover delayed transcript writes. Unsupported or missing transcript formats
remain unavailable; no token counts are inferred from tool output.

Deploy the API supporting multi-client `/guard/events/session-usage` reports
before releasing this CLI change. Production verification requires one fresh
session per client after sync; existing tool rows are not retroactively filled.

### Copilot CLI

On macOS, Linux, and Windows, `conduct guard sync` detects the `copilot` executable
or its configuration directory independently of the VS Code extension. It creates
or updates the Conduct MCP entry and installs managed hooks at
`~/.copilot/hooks/conduct-guard.json` (or `$COPILOT_HOME/hooks/conduct-guard.json`).
Other MCP servers and hook files are preserved. Restart Copilot after syncing.

Pre-tool hooks use the shared Guard policy engine; blocked calls return a Copilot
deny decision. Allowed calls retain Copilot's own permission checks. Post-tool
hooks record success or failure as separate audit events linked by session ID;
they do not infer model token counts. This does not configure or replace the
GitHub-hosted model provider, and does not imply Gateway spend coverage.

The adapter returns a deny decision if its Guard subprocess exceeds 20 seconds,
before Copilot's configured 30-second hook timeout. Approval checks exceeding
that bound are denied and must be retried. Copilot's outer hook timeout is itself
fail-open; user hooks can also be disabled. These are not tamper-proof enterprise
policy hooks. Use a current Copilot CLI release supporting user hooks and the
`exec`/`args` command-hook format.

```bash
# Add to a daily cron or run manually after policy changes
conduct guard sync
```

---

## Claude Desktop, VS Code and other MCP clients

The retired `conduct-mcp` and `conductguard-mcp` commands are no longer
installed. Clients that support remote MCP with OAuth (Claude.ai, ChatGPT,
GitHub Copilot in VS Code, Copilot CLI) can add `https://gateway.conductai.ai/mcp`
directly as a remote HTTP server. Clients that only launch local commands, such
as Claude Desktop, use the `mcp-remote` bridge entry shown above after
`conduct login`. See [Other MCP clients](https://github.com/sseshachala/conductai/blob/main/docs/integrations/mcp-clients.md)
for both options and the config file locations.

---

## Links

- Dashboard: [conductai.ai](https://conductai.ai)
- Docs: [conductai.ai/docs](https://conductai.ai/docs)
- Issues: [github.com/sseshachala/conductai/issues](https://github.com/sseshachala/conductai/issues)
