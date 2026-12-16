# Codex

Connect Codex (CLI and desktop app) to Conduct Guard. Afterwards, policy is
checked before every tool call, the Conduct MCP server is available, and Codex
model traffic goes through the Conduct Gateway. Checked against conduct-cli
0.21.2.

Prerequisites: `python -m pip install conduct-cli`, Node.js 18+ with `npx`, and
Codex run at least once (so `~/.codex/` exists, or `$CODEX_HOME`).

## 1. Scan (no account)

```bash
conduct scan
conduct scan --project /path/to/repo     # also reads <repo>/.codex/config.toml
```

Codex-specific finding: AGENT-001, when `sandbox_mode = "danger-full-access"`
is combined with `approval_policy = "never"`. The CLI and the desktop app share
`~/.codex/config.toml`, so the scan reports them as separate surfaces with the
same configuration.

## 2. Sign in and preview

```bash
conduct login --no-sync
conduct guard tool setup --tool codex --dry-run
```

With an empty `~/.codex/`, the preview plans:

`~/.codex/config.toml`

```toml
[mcp_servers.conduct]
command = "npx"
args = ["-y", "mcp-remote@0.18.1", "https://gateway.conductai.ai/mcp", "--header-command", "<python> -E -m conduct_cli.mcp_headers", "--no-oauth", "--silent"]
```

`~/.codex/hooks.json` has the same shape as Claude Code's hooks: `PreToolUse`
(`<python> -m conduct_cli.hooks.pretooluse`, timeout 300), `PostToolUse`, and
`SessionStart`/`Stop`/`SessionEnd` running
`<python> -m conduct_cli.hooks.session_usage codex`.

The preview does not show Gateway changes. Those are described in the next step.

## 3. Apply

```bash
conduct guard tool setup --tool codex
```

With a Gateway configured (always on the hosted service), setup also:

- adds a `conduct` provider to `~/.codex/config.toml` and selects it:

  ```toml
  model_provider = "conduct"

  [model_providers.conduct]
  name = "Conduct Gateway"
  base_url = "https://gateway.conductai.ai/gateway/v1/openai/v1"
  env_key = "CONDUCT_GATEWAY_TOKEN"
  wire_api = "responses"
  requires_openai_auth = false
  ```

  Your previous `model_provider` is saved in `~/.conduct/codex-provider.json`
  and restored by `remove`. A `conduct` provider that you wrote yourself is
  never replaced; setup stops with an error instead.
- writes `~/.conduct/env` (exports `CONDUCT_GATEWAY_TOKEN`, `OPENAI_BASE_URL`,
  `OPENAI_API_KEY` and the Anthropic equivalents) and a marked source line in
  your shell profile.

To keep Codex on its current model provider but still get hooks and MCP, use
`conduct guard sync --no-codex-proxy` instead of `guard tool setup`. Note that
`guard sync` configures every detected tool.

## 4. Restart and verify

- **Codex CLI:** open a new terminal (or `. ~/.conduct/env`) and start `codex`.
- **Codex desktop app on macOS:** apps opened from the Dock do not read your
  shell profile. `conduct guard sync` (not `guard tool setup`) sets
  `CONDUCT_GATEWAY_TOKEN` for apps launched in the current login session. Run it
  again after each new macOS login, then fully quit and reopen Codex.

```bash
conduct guard tool verify --tool codex
```

Hook events from both the CLI and the desktop app are attributed to the `codex`
installation. Verified means the installed hook allowed a benign read and
blocked the canary, and the API recorded both. See
[Guarded setup and verification](../reference/guarded-setup-and-verification.md).

## Day two

- After upgrading the CLI: `conduct guard sync`, then restart Codex.
- Remove: `conduct guard tool remove --tool codex --dry-run`, then without
  `--dry-run`. This deletes the hooks, the `conduct` MCP entry and the
  `conduct` provider, and restores your previous `model_provider`.

Problems: [Troubleshooting](../troubleshooting.md).
