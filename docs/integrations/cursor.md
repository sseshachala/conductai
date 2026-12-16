# Cursor

Connect Cursor to Conduct Guard. Afterwards, Cursor's agent hooks check policy
before each tool call, and the Conduct MCP server is available. Conduct does not
route Cursor's model traffic. Checked against conduct-cli 0.21.2.

Prerequisites: `python -m pip install conduct-cli`, Node.js 18+ with `npx`, and
Cursor opened at least once (so `~/.cursor/` exists).

## 1. Scan (no account)

```bash
conduct scan
conduct scan --project /path/to/repo     # also reads <repo>/.cursor/mcp.json
```

Cursor findings come from its MCP entries (MCP-001 to MCP-006) and declared
tool permissions.

## 2. Sign in and preview

```bash
conduct login --no-sync
conduct guard tool setup --tool cursor --dry-run
```

With an empty `~/.cursor/`, the preview plans:

`~/.cursor/hooks.json`

```json
{
  "version": 1,
  "hooks": {
    "preToolUse":         [{ "command": "<python> -m conduct_cli.hooks.editors cursor pre",     "timeout": 25, "failClosed": true }],
    "postToolUse":        [{ "command": "<python> -m conduct_cli.hooks.editors cursor post",    "timeout": 25, "failClosed": false }],
    "postToolUseFailure": [{ "command": "<python> -m conduct_cli.hooks.editors cursor failure", "timeout": 25, "failClosed": false }]
  }
}
```

`~/.cursor/mcp.json`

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

`failClosed: true` on `preToolUse` means Cursor blocks the tool call if the
hook fails or times out.

## 3. Apply, restart, verify

```bash
conduct guard tool setup --tool cursor
# fully quit and reopen Cursor
conduct guard tool verify --tool cursor
```

Approvals behave differently in Cursor. Claude Code and Codex hooks can wait for
an approver; the Cursor hook cannot. When a rule requires approval, it denies
the call immediately with `APPROVAL PENDING`, the request ID, an approval link
and the expiry. After someone approves, retry the same action; it goes through
once.

## Optional: rules file

`conduct guard sync --cursor` also writes the active Guard policies to
`.cursorrules` in the current directory, as guidance for the model. That file is advisory. Enforcement
comes from the hook.

## Remove

```bash
conduct guard tool remove --tool cursor --dry-run
conduct guard tool remove --tool cursor
```

Problems: [Troubleshooting](../troubleshooting.md).
