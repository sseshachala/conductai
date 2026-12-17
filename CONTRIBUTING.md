# Contributing to Conduct

Thanks for wanting to help. Conduct is a runtime AI governance platform
(Guard + Router) with a canvas UI, playbook engine, and 20+ compliance
packs. Contributions of any size are welcome — bug reports, docs fixes,
new playbooks, tests, and code.

## Ground rules

- **License:** contributions are accepted under the
  [Apache License 2.0](./LICENSE), the same license the project ships
  under. By opening a PR you agree your contribution is licensed under
  Apache 2.0, including its patent grant (see Section 3 of the license).
- **Code of conduct:** by participating you agree to the
  [Contributor Covenant](./CODE_OF_CONDUCT.md).
- **Security issues:** do not open a public issue. Follow
  [SECURITY.md](./SECURITY.md) for the private reporting channel.
- **DCO / sign-off (required):** we don't require a CLA. Instead, every
  commit must be signed off (`git commit -s`), which certifies you have
  the right to submit the change under the project license. See the
  [Developer Certificate of Origin](https://developercertificate.org/).
  PRs without sign-off will be asked to rebase with `-s`.

## Getting started

```bash
git clone https://github.com/sseshachala/conductai
cd conductai
cp .env.example .env         # required — Compose declares env_file: .env on api, worker, web
docker compose up            # API on :8000, web on :3000, worker + redis
```

Docs on architecture: `docs/ARCHITECTURE.md`, `architecture-decisions/`,
and `docs/adr/` at the repo root.

### Working on the CLI only

The CLI (`packages/conduct-cli`) needs no Docker stack. Run its tests with
`HOME` pointed at a scratch directory, because several commands write under
`~/.conduct/` and into AI tool configuration (`~/.claude`, `~/.codex`, ...):

```bash
python -m venv .venv && . .venv/bin/activate
python -m pip install -e "packages/conduct-cli[test]"
HOME="$(mktemp -d)" python -m pytest packages/conduct-cli/tests -q -m 'not matrix'
```

CI runs the same tests on Python 3.9, 3.11 and 3.12 on Linux, macOS and
Windows (`.github/workflows/cli-matrix.yml`). User-visible CLI changes need a
`packages/conduct-cli/CHANGELOG.md` entry.

### Working on docs

User docs live in `docs/`. The entry points are the
[quickstart](docs/quickstart.md), [integrations](docs/integrations/README.md),
[install, upgrade and remove](docs/install.md) and
[troubleshooting](docs/troubleshooting.md). When you document a command, run
it (with a scratch `HOME`) and copy the real flags and output. Use placeholders
such as `<your-agent-token>` and never paste real tokens, workspace IDs or
customer names. Add new pages to [docs/README.md](docs/README.md) and check that
relative links and `#anchors` resolve.

## What to work on

Look for issues labelled `good first issue` or `help wanted`. If nothing
fits, open a small proposal issue before writing code — it saves a
round-trip on scope.

The areas that see the most external contribution:

- **New playbooks** — `apps/api/playbooks/*.yaml`. Add a test fixture
  and a short doc block.
- **New guard packs** — see the `conduct-*` packs. Rules are declarative
  JSON; add fixture coverage.
- **UI polish** — `apps/web` is Next.js 14 App Router with Tailwind.
- **Docs and examples.**

Please avoid opening PRs that:

- Rename or restructure large parts of the codebase without prior issue.
- Add a new dependency for something the standard library or an already-
  installed dep can do.
- Introduce a new abstraction for a single call site.

## Development conventions

- **Coding standards:** follow [the requirements below](#coding-standards). Target 500 physical lines per maintained source file; cohesive files up to 1,000 are acceptable. Constants belong in separate cohesive files, runtime values use validated configuration, and logging must be structured, correlated and redacted.
- **Python:** 3.11+, type hints required, `ruff` + `black` for style.
- **TypeScript:** `strict` mode is on; keep it that way. Avoid `any`.
- **Tests:** every non-trivial change ships a test. Framework:
  `pytest` (API), `vitest` (web unit), `playwright` (web e2e).
- **Commits:** conventional-ish. `feat:`, `fix:`, `chore:`, `docs:`,
  `test:`. Body explains the **why**, not the **what**.
- **PRs:** small and focused. One reviewable change per PR. If it needs
  to touch four packages, propose the split in an issue first.

## Coding standards

These requirements extend the existing repository guidance and apply to all FY27 stories. Read root and scoped AGENTS.md/CLAUDE.md instructions, this contribution guide, the relevant architecture contract and existing CI/lint/test configuration before changing a slice. Preserve the established security, RBAC, migration and user-interface conventions.

### File size and module boundaries

- Target **500 physical lines or fewer**, including comments and blank lines. Cohesive files between 501 and 1,000 lines are acceptable; 500 is a guideline, not a mandatory split point.
- Every new or modified hand-maintained source file must contain **no more than 1,000 physical lines**. Apply this maximum to application code, tests, constants, scripts and new migrations. Split by responsibility when the module becomes difficult to maintain or would exceed the maximum.
- Keep interfaces stable when extracting modules; prevent circular imports and preserve behavior with relevant regression coverage.
- Avoid arbitrary part-number files, minification, compressed formatting, dynamic execution or moving logic into data to evade the limit.
- Generated/third-party content, lockfiles, static data and documentation are classified separately from maintained source. Any code exclusion must identify the path, reason, owner and generator/provenance explicitly.
- Existing untouched oversized files are recorded as debt. Changing an oversized maintained source file requires splitting the affected module to satisfy the limit; do not silently allow further oversized changes.
- Preserve deployed migration history. Use new paired migrations; flag any proposed edit of an oversized historical migration for scoped review rather than rewriting history to satisfy a count.

### Constants and configuration

- Put meaningful immutable domain/protocol values and defaults in a separate cohesive module, such as `scanner_constants.py` or `scannerConstants.ts`; import them into business logic.
- Keep typed enums and wire-contract definitions in dedicated constants/types modules. Reuse framework/library constants where available.
- Do not embed magic numbers, repeated domain strings, timeout/retry values, limits, policy thresholds, pricing, workflow statuses or deployment addresses in business logic.
- Environment-specific values come through the existing validated settings/configuration layer. Workspace policy and administrator choices remain in their canonical services.
- Secrets come from approved credential storage or secret injection. Never place them in code, constants, fixtures, committed environment files or logs.
- Define defaults once, give values units and meaningful names, validate allowed ranges and document their source.
- Keep constants modules dependency-light. Avoid a single unrelated global constants dump, duplicated frontend/backend values or convenience wrappers without a real consumer.
- Ordinary syntax/structural keys and basic algorithmic literals do not justify misleading constant abstractions; the review target is meaningful domain/configuration values with one clear source of truth.

### Structured logging and audit

#### Events and context

- Use the existing backend structured logging setup in `apps/api/app/core/logging.py` and its context mechanisms. Production operational logs are structured; extend shared abstractions rather than scattering ad-hoc loggers.
- Web/server/worker code uses the agreed shared logger or telemetry boundary. Diagnostic `print` / `console.log` calls are not an application logging strategy.
- CLI user reports and machine-readable output are intentional interfaces. Keep stdout valid for that interface; send diagnostics to stderr and approved bounded local logs.
- Use stable named event identifiers from the relevant constants/event module. Include timestamp, level, component and operation/outcome.
- Preserve request/trace, job/run, workspace and agent/installation identifiers where authorized and available. Record policy/config revision, safe reason codes, duration, retry count and upstream status when relevant.
- Log meaningful operation start/progress/completion/failure and important state transitions. Record success only after the corresponding action or persistence actually succeeds; label pending, partial and unknown outcomes honestly.
- Gateway streams distinguish connection/first-byte, terminal success, upstream error, timeout, truncation and cancellation. Preserve correlation through cleanup, audit and budget settlement.

#### Levels and failure handling

- DEBUG: bounded diagnostic metadata, controlled by configuration.
- INFO: expected lifecycle events and normal decisions/outcomes.
- WARNING: recoverable faults, degradation, suspicious conditions or approaching limits that warrant attention.
- ERROR: failed operations or violated invariants requiring investigation, with safe diagnostic context.
- Log an exception once at the boundary that owns handling/reporting it. Do not duplicate the same stack at every layer or swallow a failure silently.
- Document intentionally best-effort behavior and its bounded diagnostics/metrics. An observation or telemetry failure is not proof that an action was blocked.
- Keep operational logs, security audit evidence and product analytics distinct. A log line does not replace the required durable policy/approval/credential/billing audit record.
- Avoid per-token/per-chunk/high-volume success noise. Use suitable counters, summaries or documented sampling without dropping required security audit evidence.

#### Privacy and local-only behavior

- Redact before output, persistence, export and transmission, including exception messages/stack formatting. A structured logger alone does not guarantee redaction.
- Never log credentials/tokens, authorization headers, secret-bearing URLs/query strings, raw prompts, complete tool payloads/results, private configuration or unnecessary personal data.
- Use approved metadata, safe reason codes and permitted redacted fingerprints instead of raw sensitive content.
- Honor consent, approved destinations, retention and access controls. Logging must not turn an account-free/local-only command into an implicit telemetry upload, including on warning and exception paths.
- Test secret canaries across stdout/stderr, local files, service logs, exception paths and exported telemetry where applicable.

### Verification and PR completion

Every implementation PR records:

- [ ] All added/modified maintained source files are at most 1,000 physical lines, with 500 the target; files above the target remain cohesive and any extraction preserves behavior.
- [ ] Domain/protocol constants and defaults live in dedicated files; deployment values use validated configuration; secrets use approved storage.
- [ ] Logging covers meaningful lifecycle/failure/state changes with stable events, correlation, suitable severity and redaction.
- [ ] Offline/local-only behavior remains network-free, including logging and error handling.
- [ ] Applicable tests cover successful and failed behavior, permissions/tenant boundaries and secret-canary redaction.
- [ ] Required lint, type, migration and CI checks pass; no disabled rules or blanket exemptions hide violations.
- [ ] The story's integrated user journey, operational evidence and documentation are complete for its declared delivery scope.

### Existing debt and enforcement rollout

The current-main inventory at `4727b0f8fe1473cb471b4f3939bcc6d19e2434bc` counted 2,208 tracked Python/JavaScript/TypeScript/Rust files under apps, packages, tools and scripts; 102 exceeded the 500-line target and three exceeded the 1,000-line maximum. Generated/third-party classification and other languages remain pending; this is not a claim that the codebase already complies. Run the checker with `--inventory` (below) for the current list.

**Automated:** the `Source quality` workflow (`.github/workflows/source-quality.yml`) runs `tools/source-quality/check_source_size.py` on every pull request against the merge base. It reads only changed blobs from the Git object store, fails when an added, modified, copied or renamed maintained source file (including tests, constants, scripts and new migrations) exceeds 1,000 physical lines, and reports files above the 500-line target as non-blocking warnings. Lockfiles and files under generated, vendored and fixture paths are reported as excluded; edits to an existing oversized migration are flagged for scoped review instead of failing. Run it locally with `python3 tools/source-quality/check_source_size.py --base origin/main`, or add `--inventory` to report all tracked debt.

**Advisory code checks (warn-first):** the same workflow runs `tools/source-quality/check_code_quality.py` on lines added by the pull request and emits warnings (it never fails the job unless run with `--strict`):

- `log-redaction`: in `apps/api` and `packages/conduct-cli` (non-test code), a log call (`log`, `logger`, `logging`, `structlog` receivers; `debug`/`info`/`warning`/`error`/`exception`/`critical`/`bind`) that passes a keyword, argument or f-string value whose name matches `token`, `secret`, `password`, `authorization`, `api_key`, `bearer`, `private_key` or `credential`. Names that describe a value without carrying it (`*_present`, `*_len`, `*_id`, `*_hash`, `*_prefix`, `has_*`, `is_*`, `saved_tokens`, `credential_key`) and `len()`/`bool()` results are accepted. Add `# noqa: log-redaction` on the call with a reason when a finding is a false positive.
- `env-read`: in `apps/api/app`, a new module-level `os.environ[...]`, `os.environ.get(...)` or `os.getenv(...)` outside a `config`, `settings` or `constants` module. Read environment values lazily inside functions or move them into configuration. Add `# noqa: env-read` for a justified exception.

Run it locally with `python3 tools/source-quality/check_code_quality.py --base origin/main`, or `--all` to audit every tracked file. Rules are in `tools/source-quality/code_quality_constants.py`; fixtures showing pass and fail are in `tools/source-quality/fixtures/`. These checks catch obvious cases only; redaction and local-only failure-path evidence remain review items via the PR checklist. The baseline controls they support are listed in [docs/reference/security-baseline.md](docs/reference/security-baseline.md). Making `Source quality` a required branch-protection check is a repository-settings step.

## PR checklist

Before you open the PR:

- [ ] Added/modified maintained source files target 500 lines and do not exceed 1,000; constants/configuration and structured, redacted logging meet the coding standards.
- [ ] Tests pass locally (`docker compose exec api pytest`, `pnpm test`).
- [ ] TypeScript compiles (`cd apps/web && pnpm typecheck`).
- [ ] Commit messages describe the why.
- [ ] Docs updated if behaviour changed.
- [ ] No secrets, no personal data, no customer names.

Your PR will be reviewed by a maintainer. Expect follow-up questions —
we ask them because we're trying to keep the codebase small and
understandable, not because your work isn't welcome.

## Getting help

- Open a
  [Discussion](https://github.com/sseshachala/conductai/discussions).
- Email hello@conductai.ai for anything that isn't a public issue.

Thank you.
