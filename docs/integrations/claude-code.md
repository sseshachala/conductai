# Claude Code

Connect Claude Code to Conduct Guard. Afterwards, policy is checked before every
tool call, the Conduct MCP server is available, and Anthropic API traffic can go
through the Conduct Gateway. Checked against conduct-cli 0.21.2.

Prerequisites: `python -m pip install conduct-cli`, Node.js 18+ with `npx`, and
Claude Code opened at least once (so `~/.claude/` exists).

## 1. Scan (no account)

```bash
conduct scan
conduct scan --project /path/to/repo     # also reads <repo>/.mcp.json
```

Claude Code findings include MCP-001 to MCP-006 for MCP entries and AGENT-002
when the default permission mode is `bypassPermissions`. See the
[quickstart](../quickstart.md#3-read-the-results).

## 2. Sign in and preview

```bash
conduct login --no-sync
conduct guard tool setup --tool claude-code --dry-run
```

The preview is a unified diff. With an empty `~/.claude/`, it plans these
entries (`<python>` is the interpreter that runs `conduct`):

`~/.claude/settings.json`: hooks

```json
{
  "hooks": {
    "PreToolUse":  [{ "matcher": ".*", "hooks": [{ "type": "command", "command": "<python> -m conduct_cli.hooks.pretooluse", "timeout": 300 }] }],
    "PostToolUse": [{ "matcher": ".*", "hooks": [{ "type": "command", "command": "<python> -m conduct_cli.hooks.posttooluse" }] }],
    "SessionStart": [{ "hooks": [{ "type": "command", "command": "<python> -m conduct_cli.hooks.session_usage claude-code" }] }],
    "Stop":         [{ "hooks": [{ "type": "command", "command": "<python> -m conduct_cli.hooks.session_usage claude-code" }] }],
    "SessionEnd":   [{ "hooks": [{ "type": "command", "command": "<python> -m conduct_cli.hooks.session_usage claude-code" }] }]
  }
}
```

`~/.claude.json`: user-scope MCP entry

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

The PreToolUse timeout is 300 seconds because a rule that requires approval
can make the hook wait up to 240 seconds for a decision. Self-hosted
deployments use their own MCP URL (API origin + `/mcp`, or `--mcp-url` at login).

## 3. Apply

```bash
conduct guard tool setup --tool claude-code
```

```text
claude-code: configured. Restart the tool. Other entries and shared credentials are unchanged.
Previous versions of the changed files: ~/.conduct/backups/tool-claude-code-<UTC time> (manifest.json maps each file)
Next: restart claude-code, then run `conduct guard tool verify --tool claude-code` to prove enforcement.
```

When the workspace has a Gateway (the hosted service always does), setup also:

- writes `~/.conduct/env`, which exports `ANTHROPIC_BASE_URL` (the Gateway's
  `/anthropic` route) and `ANTHROPIC_API_KEY` (your Conduct token);
- adds one marked line to `~/.zshrc` or `~/.bashrc` that sources that file;
- pre-approves that key in `~/.claude.json`, so Claude Code uses it instead of
  falling back to a claude.ai login.

These exports affect every Anthropic or OpenAI SDK client started from that
shell, not just Claude Code. Put your own overrides in `~/.conduct/env-override`.
It is sourced last and Conduct never rewrites it.

## 4. Restart and verify

Quit every Claude Code session. Open a new terminal (or `. ~/.conduct/env`),
then start Claude Code again.

```bash
conduct guard tool verify --tool claude-code
conduct guard tool verify --tool claude-code --json --strict   # for scripts
```

The result has three lines: configured, observed and verified. Only
`verified` shows that the installed hook allowed a benign action and blocked
the `conduct-verify-canary` rule, with both decisions recorded by the API. See
[Guarded setup and verification](../reference/guarded-setup-and-verification.md).

## Day two

- **Policy changes:** the hook syncs policy automatically. `conduct guard sync`
  forces it.
- **After upgrading the CLI:** run `conduct guard sync` and restart Claude
  Code. See [Upgrade](../install.md#upgrade).
- **Long sessions:** when the Conduct token rotates, a long-running session
  keeps the old `ANTHROPIC_API_KEY` until you restart it (0.21.2 behaviour).
- **Remove:** `conduct guard tool remove --tool claude-code --dry-run`, then
  without `--dry-run`. Delete the source line from your shell profile if you no
  longer use the Gateway.

Problems: [Troubleshooting](../troubleshooting.md).
