# ConductGuard — Hook & Tool Coverage

ConductGuard intercepts AI tool calls by registering native hooks in Claude Code, Codex, Copilot CLI, Cursor and Windsurf. This document explains how the hooks work, which events fire, and what each decision type means. What each surface does on replies, approvals, errors and when Guard is unreachable is listed in [Surface capabilities](enforcement_coverage.generated.md#surface-capabilities).

This page describes the hook mechanism. Rule-by-rule capability claims are not
maintained here: they are generated from the same machine-readable pack
metadata used by CI and the API. See the
[Generated Enforcement Evidence Matrix](enforcement_coverage.generated.md).

---

## Hook Architecture

```
Claude Code
    │
    ├── PreToolUse hook  ─── fires BEFORE the tool executes
    │       │
    │       ├── Exit 0  → tool runs normally
    │       ├── Exit 2  → tool is BLOCKED; message shown to user
    │       └── Exit other → hook error; Claude Code does NOT block on it
    │
    └── PostToolUse hook ─── fires AFTER the tool executes
            │
            └── Records tokens, cost, session summary to API;
                scans tool output (a block hit denies the next call)
```

Both hooks call the same launcher: `~/.conduct/hook.py`

The hook reads `event_type` from stdin JSON to determine which path to execute.

---

## PreToolUse — What It Checks

Every tool call passes through two checks in order:

### 1. Spend budget check

Calls `/guard/spend/budget-check` with:
- `workspace_id`
- `clerk_user_id` (for per-developer cap enforcement)
- `monthly_cost_usd` (current month spend)

If `hard_blocked: true`, the hook exits 2 with a user-friendly message:

```
Your team's monthly AI budget of $50.00 has been reached.
New tool calls are paused until the limit is raised.
Contact your security team.
```

### 2. Policy rule check

Evaluates the tool call against the cached, signed policy (`~/.conduct/policy.json`). A policy that is missing, unreadable or fails its signature check blocks the call when the workspace fail mode is `fail_closed` (the default). Rules are matched in order:

| Field | Match logic |
|---|---|
| `match_tool` | Exact match on tool name (e.g. `bash`) |
| `match_pattern` | Substring or regex match on the tool's input |
| `match_path_pattern` | Glob match on any file path in the input |

First matching rule wins. Actions:

| Action | Exit code | Effect |
|---|---|---|
| `block` | 2 | Tool is blocked; message shown to user |
| `warn` | 0 | Tool runs; warning logged to audit |
| `audit` | 0 | Tool runs; event logged silently |
| `approval` | 2 until approved | Creates an approval request. Claude Code and Codex wait up to 240 s; other tools deny with an approval-pending message, and the retry after approval runs once |

---

## PostToolUse — What It Records

After a tool call completes, the hook sends an audit event to `/guard/events` with:

- `tool_call` — tool name
- `input_summary` — truncated tool input
- `decision` — allow / block / warn
- `rule_id`, `rule_message` — if a rule matched
- `tokens_before`, `tokens_after`, `tokens_saved` — token counts
- `cost_usd_before`, `cost_usd_after` — cost in USD
- `tool_use_id` — Claude's internal tool use ID
- `hook_session_id` — the Claude Code session ID
- `duration_ms` — hook execution time

---

## AI Tools Covered

| Tool | Hook mechanism | Notes |
|---|---|---|
| **Claude Code** | Native PreToolUse/PostToolUse | Tool output scanned; approvals wait up to 240 s |
| **Codex CLI** | Native PreToolUse/PostToolUse | Tool output scanned; approvals wait up to 240 s |
| **Copilot CLI** | Native preToolUse/postToolUse | No output scan; approvals deny until approved |
| **Cursor** | Native preToolUse/postToolUse (failClosed) | No output scan; approvals deny until approved |
| **Windsurf** | Native pre/post read_code, write_code, run_command, mcp_tool_use | No output scan; approvals deny until approved |
| **Gemini CLI** | Conduct MCP via `npx mcp-remote` | Experimental, agent-invoked checks only |

---

## Tool Call Types Intercepted

All tool calls that Claude Code sends to its PreToolUse hook are checked — not just file writes or shell commands. This includes:

| Tool name | What it does |
|---|---|
| `bash` | Shell command execution |
| `edit` / `write` | File writes |
| `read` | File reads |
| `glob` / `grep` | File searches |
| `web_search` / `web_fetch` | Web access |
| `computer` | Computer use (screenshots, clicks) |
| Custom MCP tools | Any tool registered via MCP |

---

## Policy Rule Matching — Examples

**Block `rm -rf` commands:**
```
match_tool: bash
match_pattern: rm -rf
action: block
message: Destructive delete blocked by team policy. Use git rm or move to trash.
```

**Block writes to `.env` files:**
```
match_tool: write
match_path_pattern: **/.env*
action: block
message: Writing to .env files is blocked. Store secrets in the credential vault.
```

**Warn on force push:**
```
match_tool: bash
match_pattern: git push.*--force
action: warn
message: Force push detected. Make sure you've coordinated with your team.
```

---

## Hook Sync Cadence

The hook refreshes `~/.conduct/policy.json` from the local daemon when it is running, or from the Guard API at most once a minute. A failed refresh keeps the cached policy. The policy decision itself reads only the local cache; the spend budget check is the one network call, and it fails open.
