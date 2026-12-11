# ConductAI coding standards

Read this file, root and scoped CLAUDE.md instructions, [CONTRIBUTING.md](CONTRIBUTING.md#coding-standards), and the relevant architecture/CI guidance before implementation. Apply the latest user requirements alongside the existing security and migration rules.

- Target **500 physical lines or fewer** per maintained source file, including tests and constants. Cohesive files may contain up to **1,000 physical lines**; split by responsibility when needed, without forced fragmentation at 500. New or modified maintained files must not exceed 1,000 lines. Do not compress code to evade the limit; preserve deployed migration history.
- Put meaningful domain/protocol constants and defaults in separate cohesive constants/types files. Use validated configuration for deployment/runtime values and approved storage for secrets; avoid magic values and duplicated sources of truth.
- Use structured shared logging with appropriate levels, stable events, correlation IDs, lifecycle/outcome and safe error context. Redact before output/storage/transmission; never log secrets, raw prompts/tool payloads or unnecessary personal data.
- Preserve clean CLI stdout and send diagnostics to stderr. Honor local-only/no-network modes on success, warning and exception paths; logging must not upload telemetry implicitly.
- Include relevant failure, permission, redaction and operational verification. These standards are part of every FY27 story's definition of done. E01-S07 (#2684) tracks CI enforcement and the existing oversized-file inventory.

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
rtk discover            # Analyze Codex sessions for missed RTK usage
rtk proxy <cmd>         # Run command without filtering (for debugging)
rtk init                # Add RTK instructions to AGENTS.md
rtk init --global       # Add RTK to ~/.Codex/AGENTS.md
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

Prefer booster MCP tools over native file reads:
- `search_context` instead of searching files — semantic search across all indexed symbols
- `smart_read` instead of reading full files — returns only the relevant symbol slices for a task
- `get_symbols` to survey a file's structure before reading it
- `route_model` at the start of any non-trivial task to pick the right model tier

Run `booster gain` to see token savings.
<!-- booster:end -->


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
