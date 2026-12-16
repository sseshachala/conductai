# Five-minute quickstart

Install the published CLI, scan your AI tool configuration offline, read the
results, and then, if you want, connect an account and verify Guard on one tool.

Steps 1 to 3 need no account. The scan itself makes no network requests.
Steps 4 to 6 are optional and need a Conduct account.

Checked against `conduct-cli` 0.21.2 from PyPI.

| Step | Account | Typical time |
| --- | --- | --- |
| 1. Install | No | 10–20 s |
| 2. Scan | No | under 1 s |
| 3. Read the results | No | 2–3 min |
| 4. Sign in (optional) | Yes | 1 min |
| 5. Connect Guard to one tool | Yes | 1 min |
| 6. Verify enforcement | Yes | under 1 min |

---

## 1. Install

Requires Python 3.9 or later. CI tests 3.9, 3.11 and 3.12 on Linux, macOS and
Windows. See [Install, upgrade and remove](install.md) for details.

```bash
python3 -m venv ~/.venvs/conduct          # optional: keep the CLI in its own venv
. ~/.venvs/conduct/bin/activate
python -m pip install conduct-cli
python -m pip show conduct-cli | head -2  # Name / Version
conduct --help
```

`conduct` has no `--version` flag. Use `python -m pip show conduct-cli`.

Most commands other than `conduct scan`, including `conduct --help`, check PyPI
for a newer release once a day and upgrade automatically. Set
`CONDUCT_NO_AUTOUPDATE=1` to turn this off. See
[Automatic updates](install.md#automatic-updates).

## 2. Run a local scan

```bash
conduct scan
```

The scan reads the user-level configuration of Claude Code, Codex, Cursor,
Windsurf and Copilot CLI. To include a project's MCP files (`.mcp.json`,
`.codex/config.toml`, `.cursor/mcp.json`), name the project explicitly:

```bash
conduct scan --project /path/to/your/repo
```

No sample configuration of your own? Use the demo project in this repository:

```bash
git clone --depth 1 https://github.com/sseshachala/conductai
conduct scan --project conductai/docs/examples/local-scan-demo
```

What the scan does not do: it makes no network requests and starts no
configured MCP servers. It reads no Conduct credentials and changes no files.
Options such as `--server` and `--token` are rejected for `scan`.

## 3. Read the results

The demo project produces three findings:

```text
ConductAI local scan

Status: complete
Agent configuration locations detected: 1
Findings: 3

Assessment summary:
  Coverage: complete
  Findings: 3 (1 high, 1 medium, 1 low)
  ...
[high] MCP-002: Remote MCP endpoint uses unencrypted HTTP
[medium] MCP-004: MCP package launcher runs an unpinned package version
[low] MCP-003: Remote MCP endpoint has no declared authentication
```

Read it top to bottom:

- **Status / Coverage.** `complete` means every supported file was read.
  `partial` or `failed` means a file was unreadable, malformed or missing, and
  the scan says which kind (for example `config_unreadable x1`). An incomplete
  scan with zero findings is not a clean result.
- **Findings.** Each finding has a severity, a rule ID, where it was found
  (client / scope / file / MCP entry number), a recommendation, its limits,
  its confidence and numbered manual fix steps. The scan never applies a fix.
- **Not assessed.** Running processes, tools that servers offer, endpoint
  authentication, effective merged settings and installed enforcement are never
  checked by a configuration scan. No findings does not mean secure.

Other formats:

```bash
conduct scan --format json > scan.json          # machine-readable, schema_version 1
conduct scan --format markdown > scan-report.md # shareable, sanitized report
conduct scan --schema > scan-report-v1.schema.json
```

Exit codes, for CI:

| Exit | Meaning |
| --- | --- |
| `0` | Scan completed (findings may exist) |
| `1` | Findings, only with `--fail-on-findings` or `--fail-on low\|medium\|high` |
| `2` | Incomplete scan (`partial`/`failed`) or invalid arguments; overrides `1` |

```bash
conduct scan --project . --fail-on high --ignore-rule MCP-003
```

The full rule list, JSON fields and privacy boundary are in the
[local scan reference](reference/local-scan.md). More finding detail and report
formats are coming in [#2695](https://github.com/sseshachala/conductai/issues/2695).

---

## 4. Sign in (optional)

From here on the commands contact the Conduct API and can change client
configuration. The scan report stays local and is not uploaded.

```bash
conduct login --no-sync   # browser sign-in; installs no hooks
conduct switch            # list workspaces; `conduct switch "<name>"` to select one
```

`--no-sync` matters. Plain `conduct login` signs in and then runs
`conduct guard sync`, which configures every supported tool it detects. Use
`--no-sync` when you want to review changes first.

Without a browser, paste an agent token from **Settings → Agents → Issue token**:

```bash
conduct login --no-sync --token <your-agent-token>
```

Self-hosted: add `--server https://<your-api>` and, the first time,
`--web-url https://<your-console>`.

## 5. Connect Guard to one tool

Preview first. `--dry-run` prints a redacted diff and writes nothing.

```bash
conduct guard sync --dry-run                          # preview workspace policy
conduct guard tool setup --tool claude-code --dry-run
conduct guard tool setup --tool claude-code
```

`--tool` accepts `claude-code`, `codex`, `cursor`, `windsurf` and `copilot-cli`.
Setup changes only Conduct-owned hook, MCP and Gateway entries. It backs up
every file it changes to `~/.conduct/backups/`. Restart the tool afterwards.

Per-tool details: [Integrations](integrations/README.md).

## 6. Verify enforcement

```bash
conduct guard tool verify --tool claude-code
```

Verify reports three separate states:

- **configured**: the Conduct entries are present in the client's files.
- **observed**: the API has seen a hook event from this installation.
- **verified**: a harmless canary ran through the installed hook. A benign read
  was allowed, a canary read was blocked, and the API recorded both.

Nothing is read, written or executed, and no model is called. Use `--strict`
in scripts to exit 1 unless the result is `verified`. If it reports
`unsupported` or `not_run`, see [Troubleshooting](troubleshooting.md#verify-is-not-verified).

Full semantics: [Guarded setup and verification](reference/guarded-setup-and-verification.md).
The end-to-end scan-to-enforcement journey on a fresh install is still being
accepted in [#2696](https://github.com/sseshachala/conductai/issues/2696).

---

## Next

- [Integrations](integrations/README.md): Claude Code, Codex, Cursor and other MCP clients
- [Install, upgrade and remove](install.md)
- [Troubleshooting](troubleshooting.md)
- [Local scan reference](reference/local-scan.md)
