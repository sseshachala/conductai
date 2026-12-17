# Integrations

Guides for connecting Conduct to AI coding tools. Each one follows the same
path: scan, sign in, preview, apply, restart, verify. The commands and file
contents come from `conduct-cli` 0.21.2 (`--dry-run` output with redactions).

| Client | Guide | Guard hooks | Conduct MCP | Gateway routing |
| --- | --- | --- | --- | --- |
| Claude Code | [claude-code.md](claude-code.md) | Yes | Yes | Yes (`~/.conduct/env`) |
| Codex (CLI and desktop) | [codex.md](codex.md) | Yes | Yes | Yes (`conduct` model provider) |
| Cursor | [cursor.md](cursor.md) | Yes | Yes | No |
| Other MCP clients | [mcp-clients.md](mcp-clients.md) | No | Yes | No |

`conduct guard tool` also supports `windsurf` and `copilot-cli` with the same
commands. Copilot CLI specifics are in the
[conduct-cli README](../../packages/conduct-cli/README.md#copilot-cli).

## The common path

```bash
conduct scan                                   # offline; no account needed
conduct login --no-sync                        # sign in without changing any tool
conduct guard tool setup  --tool <tool> --dry-run
conduct guard tool setup  --tool <tool>
# fully quit and reopen the tool (and open a new shell for Gateway routing)
conduct guard tool verify --tool <tool>
```

Before you start:

- **Open the tool once first.** Setup only writes into a client configuration
  directory that already exists (`~/.claude`, `~/.codex`, `~/.cursor`, ...). If
  the preview says `No configuration changes are needed` for a tool you have
  not set up, the directory is missing. See
  [Troubleshooting](../troubleshooting.md#setup-says-configured-but-nothing-changed).
- **Node.js 18+ with `npx`** on `PATH`. The Conduct MCP entry runs
  `npx -y mcp-remote@0.18.1`.
- **`conduct login` versus `--no-sync`.** Plain `conduct login` runs
  `conduct guard sync` right away. Sync configures every detected tool that you
  have not removed. Use `--no-sync` plus `guard tool setup` to change one tool
  at a time.

## What setup changes

- Only Conduct-owned entries: hooks whose command runs a `conduct_cli.hooks.*`
  module or `~/.conduct/hook.py`, and the `conduct` MCP entry (older names
  `conduct-guard`/`conductguard` are renamed). Your other hooks, MCP servers and
  settings are preserved. An existing `conduct` MCP entry that Conduct did not
  write is left unchanged, and setup stops with an error.
- Before the first change to each file, a copy goes to
  `~/.conduct/backups/tool-<tool>-<UTC time>/`. Its `manifest.json` maps each
  original path to its copy. `null` means setup created the file.
- No credential is written into client configuration. The MCP entry fetches
  the current token at connect time with
  `<python> -E -m conduct_cli.mcp_headers`, from `~/.conduct/config.json`.
- Hook commands use the interpreter that runs `conduct`. If you reinstall the
  CLI under another Python, run `conduct guard sync` or setup again.

## Where Conduct writes

| Client | Hooks | MCP entry | Gateway |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json` | `~/.claude.json` (`mcpServers.conduct`) | `~/.conduct/env` + one source line in `~/.zshrc`/`~/.bashrc` |
| Codex | `~/.codex/hooks.json` | `~/.codex/config.toml` (`[mcp_servers.conduct]`) | `[model_providers.conduct]` in `~/.codex/config.toml`, `~/.conduct/env` |
| Cursor | `~/.cursor/hooks.json` | `~/.cursor/mcp.json` (`mcpServers.conduct`) | none |
| Windsurf | `~/.codeium/windsurf/hooks.json` | `~/.codeium/windsurf/mcp_config.json` | none |
| Copilot CLI | `~/.copilot/hooks/conduct-guard.json` | `~/.copilot/mcp-config.json` | `~/.conduct/env` |

`CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `COPILOT_HOME` move the corresponding
root. With `--project <dir>`, setup also removes stale Conduct entries from that
project's `.mcp.json`, `.codex/config.toml` or `.cursor/mcp.json`. Project
entries take precedence over the user entry that setup keeps current.

## Remove

```bash
conduct guard tool remove --tool <tool> --dry-run
conduct guard tool remove --tool <tool>
```

`remove` also stops `conduct guard sync` from reinstalling that tool until you
run setup again. `disable` does the same thing under a different name. Full
uninstall: [Install, upgrade and remove](../install.md#remove).

## Related

- [Guarded setup and verification](../reference/guarded-setup-and-verification.md): states, canary and records
- [MCP client acceptance](../reference/mcp-client-support.md): tested client surfaces
- [Tool catalog](../reference/tool-catalog.md): the adapters behind scan and setup
- [Proliferate](proliferate.md): Guard inside a Proliferate install
