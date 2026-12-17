# Guarded setup and verification

`conduct guard tool` takes a developer from a scan finding to a reviewed setup
and a harmless proof that a Guard policy is enforced on their installation
(story #2696, journey J03).

```sh
conduct scan                                         # finding: client not protected
conduct guard tool setup  --tool claude-code --dry-run   # review the planned edits
conduct guard tool setup  --tool claude-code             # apply (backups are kept)
# restart the client
conduct guard tool verify --tool claude-code             # configured / observed / verified
conduct guard tool remove --tool claude-code --dry-run   # review a safe removal
```

Supported canary clients: Claude Code, Codex, Copilot CLI, Cursor and Windsurf.
Other catalog tools report `verified: unsupported`.

## Review and apply

- `--dry-run` prints a unified diff of each hook and MCP configuration file the
  command would change and writes nothing (no state, lock or backup files).
  Credentials are redacted. Gateway environment files are described, not shown.
- Setup, disable and remove change only Conduct-owned entries. Hooks, MCP
  servers and settings that Conduct does not own are preserved, and an existing
  user-owned `conduct` MCP entry is never replaced.
- Before the first change to each file, the previous version is copied to
  `~/.conduct/backups/tool-<tool>-<UTC time>/` (owner-only permissions).
  `manifest.json` maps each original path to its copy; `null` means the command
  created the file. Restore by copying a file back; remove created files.
- Remove deletes Conduct's hooks, MCP entry and Gateway provider entry only, and
  stops automatic reinstallation until setup is run again.

## The three states

| State | Source | What it shows | What it does not show |
| --- | --- | --- | --- |
| Configured | Local configuration files | Conduct-managed hook, MCP or Gateway entries are present | That the client runs them, or that anything is blocked |
| Observed | API: latest installation-linked hook event (canaries excluded) | The hook ran on this installation at that time (`stale` after 7 days) | That the hook blocks anything |
| Verified | Canary run plus API evidence | The installed hook allowed a benign action and blocked the canary, and the API recorded both for this installation and user | That every tool call, MCP call or model request is governed |

Only `verified` sets `enforcement_verified: true`. Configuration alone is never
reported as protection.

## The harmless canary

Verify runs the exact Conduct-owned pre-tool hook command from the client's
configuration twice, with the client's own payload format:

1. a read of `conduct-guard-verify/allow-<random>.txt` — expected **allow**;
2. a read of `conduct-guard-verify/conduct-guard-verify-canary-<random>` —
   expected **block** by the conduct-base rule `conduct-verify-canary`.

The paths are relative and never created. The hook only evaluates policy:
nothing is read, written or executed, no model or provider is called and no
provider charge is possible. Each hook run is limited to 30 seconds; waiting
for API evidence is limited by `--wait` (default 20, maximum 60 seconds).

Both decisions share one reserved session id (`c0de5afe-…`). The API keeps
canary events in the audit chain, sends no Slack, PagerDuty, email or webhook
notification for them, and does not count them as observed traffic. Verify then
reads `GET /guard/events/verification` (permission `guard.activity.view_own`,
your own events only) and requires an `allowed` and a `blocked` event linked to
this installation.

No canary runs when the API is unreachable, denies the lookup, or does not yet
support verification, so nothing is queued to upload later.

## Results and records

| `verified.state` | Meaning |
| --- | --- |
| `verified` | Allow and block happened locally and the API recorded both for this installation |
| `unconfirmed` | The hook enforced locally, but the API had not recorded both events within `--wait` |
| `failed` | The hook allowed the canary or blocked the benign read (advisory mode, a disabled rule or a broken interpreter) |
| `not_run` | Skipped: `--no-canary`, no Conduct hook, API offline/denied/unsupported |
| `unsupported` | The client has no supported pre-tool hook, or the synced policy lacks `conduct-verify-canary` |

Every run writes `~/.conduct/verification/<tool>.json` with the check time, the
three states, the canary session, local decisions, the API event ids, the rule
that blocked, the API policy hash, the local signed policy version and a
`proves` sentence stating exactly what was shown and when. Use `--json` for the
full report and `--strict` to exit 1 unless enforcement is verified.

## In the web app (Guard > Agent Discovery)

Each installation row has a **Verified** column, and the Evidence panel shows
**Protection status** as three separate rows: Configured, Observed and
Verified (synthetic test). The summary counts installations with a current
verification. The panel also lists the guided steps for that tool: review with
`setup --dry-run`, apply, `conduct guard sync`, `verify`, and a reviewable
`remove --dry-run`.

The API builds this view in `GET /guard/discover/agents` (`protection` on each
row) and `GET /guard/discover/summary` (`verified_installations`):

| `protection.*.state` | Configured (from the latest CLI scan) | Observed (ingest path) | Verified (canary pair) |
| --- | --- | --- | --- |
| positive | `configured`, `partial` | `observed` (hook event in the last 24 h) | `verified` (pair in the last 7 days) |
| ageing | `stale` (scan older than 24 h) | `stale` (older activity recorded) | `stale` (pair 7–30 days old; re-run verify) |
| negative | `not_configured`, `unreadable`, `unknown` (legacy row) | `not_observed` | `not_verified`, `unsupported` (no pre-tool hook canary) |

`verified` needs an `allowed` event and a `blocked` event under
`conduct-verify-canary` that share one reserved session and the same stored
installation id, in the same workspace. The row records when (`verified_at`), the rule,
the server policy hash, both audit event ids and tool-use ids, and whether a
user or an agent identity sent them. It also carries a `proves` sentence and
`synthetic: true`. A block on its own, a block under another rule, an ordinary
session, or a pair from another installation or workspace never counts.
Pairs older than 30 days are not shown. They stay in the audit chain.
Configured is self-reported by the CLI scan and is never shown as protection.

**Synthetic events in metrics.** Canary rows can be identified by
`app.modules.guard.verification.synthetic_event_clause(GuardAuditEvent)`
(reserved `c0de5afe-` session prefix). Activity, block and false-positive
metrics should exclude them.

## Upgrade requirements

- **CLI:** conduct-cli with `conduct guard tool verify --strict` (this release).
- **API:** a deployment that serves `GET /guard/events/verification` and seeds
  conduct-base **2.19.0** or later. Older APIs return `verified: not_run` with an
  upgrade message; no canary is sent to them.
- **Policy:** run `conduct guard sync` (or wait for the hook's automatic sync)
  so the local signed policy contains `conduct-verify-canary`. If a workspace
  admin disables that rule, verify reports `unsupported` instead of guessing.
- **Clients:** re-run `conduct guard tool setup --tool <tool>` after upgrading
  the CLI so the hook points at the current interpreter, then restart the client.
- **Web status:** the Verified column needs an API that returns `protection`
  on discovery rows. Against an older API the page shows "Not reported" and
  never implies verification.
- **Codex attribution:** hook events from Codex CLI now map to the `codex`
  installation, so observed and verified evidence link to the right inventory row.

## Event origin (device, hostname, OS, client)

Guard events and gateway requests say which machine and client produced them,
so an admin can tell two sessions of the same user apart and find the device
behind a block.

**Hook events.** Every `POST /guard/events` and `/guard/events/usage` body carries:

| Field | Example | Source |
|---|---|---|
| `hostname` | `dev-box.local` | the OS host name |
| `os_info` | `macOS 15.5 arm64`, `Linux 6.8 x86_64`, `Windows 11` | the OS name, version and CPU |
| `device_id` | random UUID | `~/.conduct/discovery-device-id`, the same id `conduct scan sync` uses; not a hardware or user id |
| `client_version` | `0.22.0` | installed conduct-cli |

The hook session id (`hook_session_id`) was already sent and is unchanged.

**Gateway requests.** `conduct guard sync` and `conduct guard tool setup` add
`x-conductai-device-id`, `x-conductai-hostname` and `x-conductai-os` to model
requests:

- **Claude Code:** a marked block in `~/.conduct/env` (`env.ps1` on Windows)
  merges them into `ANTHROPIC_CUSTOM_HEADERS`. Header lines you set yourself
  are kept; only these three are replaced, so sourcing the file again changes
  nothing. Set your own headers before the file is sourced, or append to the
  variable in `~/.conduct/env-override`; assigning it there replaces the
  Conduct lines. `conduct guard tool remove --tool claude-code` turns the block
  into one that only deletes the three Conduct lines.
- **Codex:** `http_headers` on the managed `conduct` provider in
  `~/.codex/config.toml`. Removing Codex deletes the provider and its headers.
- **Copilot CLI:** not sent. Its `COPILOT_PROVIDER_*` settings have no
  documented custom-header option.

The API also stores the client IP address of hook events on the Guard session.

**Sanitizing.** Control characters are removed and values are capped at 255
(hostname) and 128 (OS) characters. Header values are also limited to
printable ASCII, so an unusual host name cannot break model requests.

**Personal data.** A host name often contains a person's name, and an IP
address can identify a person. Both are stored with the audit event and the
Guard session, and are kept and deleted under the workspace's audit retention
settings ([Audit retention](audit-retention.md)). Include them in your privacy
notice to developers.
