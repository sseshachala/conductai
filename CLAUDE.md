# Conduct

## About
**Owner:** Sudhi
**Purpose:** Building Conduct — runtime governance for AI agents (Guard: one policy across LLM gateway, MCP, CLI). Workflows are a Guard feature: governed-response playbooks (incident response, approved prod changes, autopilot fixes). FastAPI backend, Next.js UI, Redis worker, 20 playbooks.

## Coding and review requirements

Follow [AGENTS.md](AGENTS.md), [CONTRIBUTING.md coding standards](CONTRIBUTING.md#coding-standards), and the nearest scoped instructions. Target 500 physical lines per maintained source file; cohesive files up to 1,000 are acceptable, with 1,000 the maximum for new/modified maintained files. Keep separate constants/configuration and structured redacted logging. Preserve the security and migration rules below.

## Agent Work — Always-On Watchdog
When working on playbooks (`apps/api/playbooks/`), brain block prompts, turn budgets, or block chaining: activate `/agent-builder` skill. It enforces the review checklist for every agent capability change:
- Per-block `max_turns` set explicitly
- `plan_fix` (mode: single) before any `mode: agentic` block
- Memory blocks: `recall_context` before, `record_outcome` after
- Single-turn blocks output JSON only — no prose
- Proxy mode: one `run_shell` packs everything; sandbox: no GitHub API calls

---

<!-- rtk-instructions v2 -->
# RTK (Rust Token Killer) - Token-Optimized Commands

## Golden Rule

**Always prefix commands with `rtk`**. If RTK has a dedicated filter, it uses it. If not, it passes through unchanged. This means RTK is always safe to use.

**Important**: Even in command chains with `&&`, use `rtk`:
```bash
# ❌ Wrong
git add . && git commit -m "msg" && git push

# ✅ Correct
rtk git add . && rtk git commit -m "msg" && rtk git push
```

## RTK Commands by Workflow

### Build & Compile (80-90% savings)
```bash
rtk cargo build         # Cargo build output
rtk cargo check         # Cargo check output
rtk cargo clippy        # Clippy warnings grouped by file (80%)
rtk tsc                 # TypeScript errors grouped by file/code (83%)
rtk lint                # ESLint/Biome violations grouped (84%)
rtk prettier --check    # Files needing format only (70%)
rtk next build          # Next.js build with route metrics (87%)
```

### Test (60-99% savings)
```bash
rtk cargo test          # Cargo test failures only (90%)
rtk go test             # Go test failures only (90%)
rtk jest                # Jest failures only (99.5%)
rtk vitest              # Vitest failures only (99.5%)
rtk playwright test     # Playwright failures only (94%)
rtk pytest              # Python test failures only (90%)
rtk rake test           # Ruby test failures only (90%)
rtk rspec               # RSpec test failures only (60%)
rtk test <cmd>          # Generic test wrapper - failures only
```

### Git (59-80% savings)
```bash
rtk git status          # Compact status
rtk git log             # Compact log (works with all git flags)
rtk git diff            # Compact diff (80%)
rtk git show            # Compact show (80%)
rtk git add             # Ultra-compact confirmations (59%)
rtk git commit          # Ultra-compact confirmations (59%)
rtk git push            # Ultra-compact confirmations
rtk git pull            # Ultra-compact confirmations
rtk git branch          # Compact branch list
rtk git fetch           # Compact fetch
rtk git stash           # Compact stash
rtk git worktree        # Compact worktree
```

Note: Git passthrough works for ALL subcommands, even those not explicitly listed.

### GitHub (26-87% savings)
```bash
rtk gh pr view <num>    # Compact PR view (87%)
rtk gh pr checks        # Compact PR checks (79%)
rtk gh run list         # Compact workflow runs (82%)
rtk gh issue list       # Compact issue list (80%)
rtk gh api              # Compact API responses (26%)
```

### JavaScript/TypeScript Tooling (70-90% savings)
```bash
rtk pnpm list           # Compact dependency tree (70%)
rtk pnpm outdated       # Compact outdated packages (80%)
rtk pnpm install        # Compact install output (90%)
rtk npm run <script>    # Compact npm script output
rtk npx <cmd>           # Compact npx command output
rtk prisma              # Prisma without ASCII art (88%)
```

### Files & Search (60-75% savings)
```bash
rtk ls <path>           # Tree format, compact (65%)
rtk read <file>         # Code reading with filtering (60%)
rtk grep <pattern>      # Search grouped by file (75%). Format flags (-c, -l, -L, -o, -Z) run raw.
rtk find <pattern>      # Find grouped by directory (70%)
```

### Analysis & Debug (70-90% savings)
```bash
rtk err <cmd>           # Filter errors only from any command
rtk log <file>          # Deduplicated logs with counts
rtk json <file>         # JSON structure without values
rtk deps                # Dependency overview
rtk env                 # Environment variables compact
rtk summary <cmd>       # Smart summary of command output
rtk diff                # Ultra-compact diffs
```

### Infrastructure (85% savings)
```bash
rtk docker ps           # Compact container list
rtk docker images       # Compact image list
rtk docker logs <c>     # Deduplicated logs
rtk kubectl get         # Compact resource list
rtk kubectl logs        # Deduplicated pod logs
```

### Network (65-70% savings)
```bash
rtk curl <url>          # Compact HTTP responses (70%)
rtk wget <url>          # Compact download output (65%)
```

### Meta Commands
```bash
rtk gain                # View token savings statistics
rtk gain --history      # View command history with savings
rtk discover            # Analyze Claude Code sessions for missed RTK usage
rtk proxy <cmd>         # Run command without filtering (for debugging)
rtk init                # Add RTK instructions to CLAUDE.md
rtk init --global       # Add RTK to ~/.claude/CLAUDE.md
```

## Token Savings Overview

| Category | Commands | Typical Savings |
|----------|----------|-----------------|
| Tests | vitest, playwright, cargo test | 90-99% |
| Build | next, tsc, lint, prettier | 70-87% |
| Git | status, log, diff, add, commit | 59-80% |
| GitHub | gh pr, gh run, gh issue | 26-87% |
| Package Managers | pnpm, npm, npx | 70-90% |
| Files | ls, read, grep, find | 60-75% |
| Infrastructure | docker, kubectl | 85% |
| Network | curl, wget | 65-70% |

Overall average: **60-90% token reduction** on common development operations.
<!-- /rtk-instructions -->


<!-- booster:start -->
## Agent Booster — Context-Efficient Reads

Prefer booster MCP tools over native Read/Grep:
- `mcp__agent-booster__search_context` instead of Grep — semantic search across all indexed symbols
- `mcp__agent-booster__smart_read` instead of Read — returns only relevant symbol slices for a task
- `mcp__agent-booster__get_symbols` to survey a file's structure before reading
- `mcp__agent-booster__route_model` at the start of any non-trivial task to pick the right model tier

Run `booster gain` to see token savings.
<!-- booster:end -->

---

## Security Rules (non-negotiable)

### Use require_permission() for all new endpoints (not require_workspace_role)
Every new FastAPI endpoint MUST use `require_permission("platform.xyz")` from `app.core.auth`.
`require_workspace_role()` is legacy — it hardcodes role name strings. `require_permission()` checks
the DB-seeded RBAC tables (roles → role_permissions → permissions) so the matrix stays in one place.

Seeded permission names to use:
- `platform.workflows.view` — read workflows (viewer+)
- `platform.workflows.edit` — create/edit/delete workflows (developer+)
- `platform.workflows.run` — trigger runs (developer+)
- `platform.runs.view` — read run history (viewer+)
- `platform.eval.view` — observability/analytics/scorecards (viewer+)
- `platform.marketplace.browse` — browse marketplace (viewer+)
- `platform.marketplace.install` — install playbooks (developer+)
- `platform.credentials.manage` — manage credentials (developer+)
- `platform.members.manage` — invite/remove members (admin)
- `platform.workspace.edit` — workspace settings (admin)
- `platform.audit_log.view` — audit log (security+)
- `guard.policies.view` — read guard policies (viewer+)
- `guard.policies.edit` — edit guard policies (security+)
- `guard.activity.view_all` — all members' activity (security+)
- `guard.activity.view_own` — own activity only (developer+)
- `guard.spend.view_all` — all spend data (security+)
- `guard.spend.view_own` — own spend data (developer+)
- `guard.spend.budgets.edit` — set budgets (admin)
- `guard.settings.edit` — guard settings/Slack (admin)

```python
# ❌ Legacy — do not use for new endpoints
_role: str = Depends(require_workspace_role("admin", "developer"))

# ✅ Correct — use for all new endpoints
_: str = Depends(require_permission("platform.workflows.run"))
```

### Auth at the resource layer
Every FastAPI endpoint under `apps/api/` MUST have an auth dependency (`Depends(get_current_user)`, `Depends(get_guard_org_id)`, or equivalent). Never skip auth because a caller is trusted upstream (MCP tool, internal service, canvas block). Verify identity at the resource, every time.

When adding a new router endpoint, check: is there an auth `Depends` in the signature? If not, add it before committing.

### MCP is not a security boundary
MCP tools (Agent Booster, any future Conduct MCP server) are transport, not auth. If a Conduct API is ever exposed via MCP, the API endpoint itself must enforce the same auth it would over HTTP. The MCP hop adds zero security.

### No path traversal in file-reading tools
Any tool that reads files by user-supplied path must resolve the path and verify it stays within the project root before reading. Pattern: `resolved.relative_to(root.resolve())` — raise/return error if this throws.

### Schema changes require paired migrations in the same PR
Every new or modified ORM declaration under `apps/api/app/models/` and `apps/api/app/modules/**/models.py` MUST ship with the paired Alembic migration in the same PR. No exceptions.

**Applies to:** new `Column()`, new/modified `Index()`, new/modified `UniqueConstraint()`, new/modified `ForeignKey()`, `nullable=` flips, type changes, `server_default` changes.

**Enforcement:**
- CI runs `test_alembic_check_no_schema_drift` on every PR — merging with drift is blocked.
- Every `Index()`, `UniqueConstraint()`, and `ForeignKey()` must have an explicit `name=` arg. Auto-generated names diverge between SQLAlchemy and Postgres, producing false drift ops.
- Look up existing constraint names in `apps/api/alembic/versions/` before declaring — never guess. Migration files are the source of truth.

**Never run `alembic revision --autogenerate` on this repo** — it proposes destructive `DROP INDEX` ops for every orphan (see PR #1280 for the failure mode). Use `alembic check` only to diagnose; hand-write migrations to fix.

**Why:** The ~68 drift ops eliminated in Sessions 1-3 (PRs #1337–#1374) accumulated because model changes shipped without paired migrations for months. The drift regression test is now the gate that prevents this class of bug from re-entering.



<!-- booster-verbosity:start -->
Be concise. No filler. No preamble. State results directly. One sentence per idea. Code examples over explanations.
<!-- booster-verbosity:end -->

<!-- ConductGuard — managed by conduct guard sync -->
## ConductGuard Policy
At the start of every conversation:
- Call `guard_activity` ONCE with a one-line summary of what the user is asking.

Then, for the request itself:
- Call `guard_check` ONCE per intent — not per file, per command, or per edit.
- Re-check only when scope changes (reads → writes, local → network, or a new task).
- If BLOCKED: stop and explain the policy rule to the user.
- If WARNING: proceed but surface the warning inline.
- If the response is `ok` or empty: proceed silently. Do NOT narrate it in the chat.

Example:
1. User asks to fix a bug → call `guard_activity` once with the summary.
2. Before starting the code changes → call `guard_check` once with the intent (e.g. `write_file`, `bash`).
3. Do NOT re-check for every subsequent read or edit in the same task.

Never write secrets to files or output. Never send PII to external endpoints.
<!-- /ConductGuard -->
