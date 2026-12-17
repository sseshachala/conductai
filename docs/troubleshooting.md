# Troubleshooting

Common problems with `conduct-cli`, `conduct scan` and Guard setup, with the
exact messages the CLI prints. Checked against conduct-cli 0.21.2.

When you report a problem, include the output of
`python -m pip show conduct-cli | head -2`, your OS and Python version, and
the command you ran. Redact tokens (`cond_agt_…`), workspace names and paths.
Security problems go to [SECURITY.md](../SECURITY.md), not a public issue.

## Install and version

### `conduct: error: unrecognized arguments: --version`

The CLI has no `--version` flag. Use:

```bash
python -m pip show conduct-cli | head -2
```

### `conduct: command not found` after `pip install`

pip installed the script into a directory that is not on `PATH`. Either activate
the venv you installed into, or run `python -m pip show -f conduct-cli | grep bin/conduct`
to find it. `pipx install conduct-cli` puts it on `PATH` for you.

### The CLI upgraded itself

Against the hosted service, most commands check PyPI once a day and upgrade
automatically. Set `CONDUCT_NO_AUTOUPDATE=1` to stop this. See
[Automatic updates](install.md#automatic-updates).

## Local scan

### `Status: partial` or `failed`, exit code 2

A supported file was unreadable, malformed or too large, or the `--project`
directory does not exist. The summary names the issue type, for example
`Coverage: partial (config_unreadable x1)`. Fix or remove the file and scan
again. Exit 2 takes precedence over findings, so a CI job fails rather than
treating an incomplete scan as clean.

To see which file was affected, run `conduct scan --format json` and read the
`issues` array. The scan names files only by catalog-relative labels such as
`<project>/.mcp.json` and never prints their contents.

### `Agent configuration locations detected: 0`

None of the supported clients' user configuration files exist under your home
directory, and no `--project` was given. Pass `--project /path/to/repo` to
include a project's `.mcp.json`, `.codex/config.toml` or `.cursor/mcp.json`.
The scan does not search subdirectories.

### `conduct scan --server …` exits 2

Account options (`--server`, `--token`, `--workspace`) are rejected for `scan`
by design. The scan never uses an account.

### A finding I expected is missing

The scan reads configuration only. It does not read running processes, the
tools a server actually offers, endpoint authentication or effective merged
settings. Environment references such as `${VAR}` are not expanded. See the
rule table in the [local scan reference](reference/local-scan.md).

## Sign-in

### `Guard not connected. Run: conduct login`

A `conduct guard …` command needs a signed-in workspace. Run
`conduct login --no-sync` (or `conduct login` to also configure every detected
tool).

### Browser login does not open or cannot return

Use a token instead. Issue one in **Settings → Agents → Issue token**, then:

```bash
conduct login --no-sync --token <your-agent-token>
```

Tokens must start with `cond_agt_`. Self-hosted: pass `--server`, and
`--web-url` for the first browser login to a new server.

### The CLI targets the wrong workspace

`conduct login` keeps the workspace you had selected before. List and switch
with `conduct switch` and `conduct switch "<name>"`. After switching, run
`conduct guard sync` so hooks and policy match the new workspace.

## Guard setup

### Setup says "configured" but nothing changed

`conduct guard tool setup` writes only into a client configuration directory
that already exists (`~/.claude`, `~/.codex`, `~/.cursor`,
`~/.codeium/windsurf`, `~/.copilot`). If the directory is missing, the preview
prints `No configuration changes are needed`. In conduct-cli 0.21.2, setup then
still prints `configured` without writing anything. Open the client once, or
create the directory, and run setup again.

### `Tool configuration could not be completed; fix the configuration and repeat the command.`

Setup refused to edit a file. Common causes:

- the file is not valid JSON/TOML, or it is a symlink;
- an existing `conduct` MCP entry, or a Codex `conduct` model provider, was
  written by you rather than by Conduct. Rename your entry, or remove it if it
  duplicates Conduct's.

Your files are left as they were before the failed step. Earlier changes from
the same run are backed up under `~/.conduct/backups/`.

### Tool calls are blocked with rule `policy-integrity`

The local policy is unreadable or its signature does not match the workspace
key, and the workspace fail mode is `fail_closed` (the default). Run:

```bash
conduct guard sync
```

### Hooks still run an old CLI after upgrading

`conduct guard status` shows `Hook runtime: MISMATCH …` and the fix. Run
`conduct guard sync`, then restart the client.

### Approval-required actions in Cursor, Windsurf or Copilot CLI

These clients deny at once with `APPROVAL PENDING`, a request ID and a link.
After approval, retry the identical action. It runs once. Claude Code and Codex
wait up to 240 seconds instead.

## Verify is not verified

`conduct guard tool verify` prints `Configured:`, `Observed:` and `Verified:`
lines and ends with `Enforcement is NOT verified for this installation.` unless
the canary proved it. The `--json` state names are shown in brackets.

| Line shows | Meaning and fix |
| --- | --- |
| `Configured: no` (`not_configured`) or `tool not found on this device` | Setup has not run for this tool, or its directory was missing. Run setup. |
| `Configured: partly (no Conduct pre-tool hook)` (`partial`) | MCP is configured but the hook is not. Rerun setup for the tool. |
| `Observed: no installation-linked hook activity recorded` or `not recently` (`not_observed`, `stale`) | The client has not run the hook since setup, or not for 7 days. Restart the client and use it once. |
| `Observed: unknown (API unreachable)` / `(evidence lookup denied)` | The API could not be reached, or your role cannot read your own events (`guard.activity.view_own`). |
| `Verified: not_run` | `--no-canary`, no Conduct hook, or the API was unreachable, denied the lookup or is too old. Nothing was queued. |
| `Verified: unsupported` | The client has no supported pre-tool hook, or the synced policy lacks `conduct-verify-canary`. Run `conduct guard sync`. If an admin disabled that rule, it stays unsupported. |
| `Verified: FAILED` (`failed`) | The hook allowed the canary or blocked the benign read: advisory mode, a disabled rule, or a broken hook interpreter. Check `conduct guard status`. |
| `Verified: not confirmed by the API` (`unconfirmed`) | The hook enforced locally, but the API had not recorded both events in time. Retry with `--wait 60`. |

Each run writes `~/.conduct/verification/<tool>.json`.

Details: [Guarded setup and verification](reference/guarded-setup-and-verification.md#results-and-records).

## Gateway routing

### Claude Code or Codex does not go through the Gateway

The settings come from `~/.conduct/env`, which only new shells read. Open a new
terminal or run `. ~/.conduct/env`, then restart the client. On macOS, the Codex
desktop app gets `CONDUCT_GATEWAY_TOKEN` from `conduct guard sync`. Run it
again after each new login, then fully quit and reopen Codex.

### `401 Conduct session expired` in a long Claude Code session

In 0.21.2, a running session keeps the token it started with. Restart Claude
Code after the token rotates.

### Other tools started using the Gateway

`~/.conduct/env` sets `ANTHROPIC_BASE_URL`/`OPENAI_BASE_URL` for every program
started from your shell. Put per-shell overrides in `~/.conduct/env-override`,
or remove the Gateway for a client with `conduct guard tool remove`.

## MCP server does not connect

- **`npx` not found:** install Node.js 18 or later.
- **`Conduct MCP authentication unavailable; check your login and selected deployment.`**
  The bridge's header command refused. Possible causes: you are not signed in;
  the URL in the MCP entry is not your deployment's MCP URL; or
  `~/.conduct/config.json` is readable by other users. Sign in again with
  `conduct login --no-sync`, make sure the file is readable only by your own
  user, then rerun setup and restart the client.
- **Entries still run `conduct-mcp` or `conductguard-mcp`:** those commands no
  longer exist. Rerun `conduct guard tool setup --tool <tool>` or use the entry
  in [Other MCP clients](integrations/mcp-clients.md#option-b-local-stdio-bridge-any-client-that-runs-a-command).
- **Tokens inside MCP configuration** (MCP-001 on a Conduct entry): run
  `conduct mcp harden`, then `conduct mcp harden --apply`.

## Undo setup

Every setup or remove run backs up the files it changed to
`~/.conduct/backups/tool-<tool>-<UTC time>/`. `manifest.json` maps each original
path to its copy, and `null` means the run created the file. To restore, copy
the files back, then restart the client. To remove Conduct completely, see
[Install, upgrade and remove](install.md#remove).
