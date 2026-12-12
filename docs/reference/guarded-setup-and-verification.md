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
- **Codex attribution:** hook events from Codex CLI now map to the `codex`
  installation, so observed and verified evidence link to the right inventory row.
