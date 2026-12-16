# Other MCP clients

Connect any MCP client to the Conduct MCP server. This gives the client
Conduct's tools (for example `guard_check`, `guard_status` and
`conduct_current_workspace`), and the server applies workspace policy and audit
to every call. Without a pre-tool hook, the client's own built-in tools are
not checked. For hook enforcement, use a client that `conduct guard tool`
supports: [Claude Code](claude-code.md), [Codex](codex.md), [Cursor](cursor.md),
Windsurf or Copilot CLI.

Checked against conduct-cli 0.21.2.

## Endpoint

| Deployment | MCP URL |
| --- | --- |
| Hosted | `https://gateway.conductai.ai/mcp` |
| Self-hosted | `<api origin>/mcp`, or the URL given to `conduct login --mcp-url` |

## Option A: remote MCP with OAuth (no CLI needed)

Clients that support remote MCP servers with OAuth sign-in connect directly. Add
the MCP URL above as a remote (HTTP) MCP server in the client, then complete the
Conduct sign-in when the client opens the browser. The client stores and
refreshes the credential itself.

According to the [MCP client acceptance matrix](../reference/mcp-client-support.md),
these surfaces have been tested this way: Claude.ai, ChatGPT (custom MCP
plugin), GitHub Copilot in VS Code and Copilot CLI. Each client's menus and
labels change between releases, so follow the client's own documentation for
adding a remote MCP server.

## Option B: local stdio bridge (any client that runs a command)

For clients that only launch local MCP servers (for example Claude Desktop), use
the same bridge entry that `conduct guard tool setup` writes. It needs
`conduct-cli`, `conduct login` (or `conduct login --no-sync`) and Node.js 18+.

```bash
python -m pip install conduct-cli
conduct login --no-sync
python -c "import sys; print(sys.executable)"   # use this path as <python> below
```

```json
{
  "mcpServers": {
    "conduct": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote@0.18.1", "https://gateway.conductai.ai/mcp",
        "--header-command", "<python> -E -m conduct_cli.mcp_headers",
        "--no-oauth", "--silent"
      ]
    }
  }
}
```

Run the `python -c` line with the same interpreter that runs `conduct`. For
example, use the venv's `python` if you installed the CLI in a venv.

The `--header-command` runs each time the bridge connects. It prints an
`Authorization` header for the current sign-in, read from
`~/.conduct/config.json`. No token is stored in the client's configuration, so
token rotation needs no edit. Restart or reconnect the client after you sign in
again or switch workspaces.

The header command refuses to run, and the client then fails to connect, if:

- the URL in the entry differs from the MCP URL of the deployment you signed in to;
- `~/.conduct/config.json` is readable by other users (it must be owner-only);
- it is run outside the bridge, for example in a terminal.

Claude Desktop keeps this file at
`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS and
`%APPDATA%\Claude\claude_desktop_config.json` on Windows. Merge the `conduct`
entry into the existing `mcpServers` object. Do not replace the object.

> The older `conduct-mcp` and `conductguard-mcp` commands no longer exist.
> Replace any configuration that still runs them with the entry above.

## Migrating old entries that contain tokens

Older Conduct setups wrote the agent token into MCP configuration. Preview and
migrate those entries locally, with no network calls:

```bash
conduct mcp harden            # preview
conduct mcp harden --apply    # rewrite Conduct-owned entries; restart affected clients
```

`conduct scan` reports inline credentials in any MCP entry as MCP-001.

## Check the connection

Ask the client to call `guard_status` or `conduct_current_workspace`. A
successful call returns your workspace. If the call fails, see
[Troubleshooting](../troubleshooting.md#mcp-server-does-not-connect).
