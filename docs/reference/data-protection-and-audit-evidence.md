## Data protection and audit evidence

Operator reference for Guard redaction, chain verification, export verification and retention.
This describes engineering controls. It makes no certification or compliance claim.

### Redaction coverage

Credentials are replaced with `[REDACTED:<label>]` before they are stored or returned. The server
redacts even when a client already did (`apps/api/app/modules/guard/audit_redaction.py`).

| Path | Fields redacted |
| --- | --- |
| Hook ingest (`POST /guard/events`) | `input_summary` (after base64url decode), `rule_message`, `tool_call`, `blast_radius`, `evaluated_rules` |
| Hook usage (`POST /guard/events/usage`) | `result_summary`, `blast_radius` |
| MCP `guard_check` / `guard_check_prompt` | `input_summary`, prompt prefix, `rule_message` |
| Gateway audit (`record`, `insert_accepted`, `finalize`) | prompt summary, `result_summary`, `rule_message`, `evaluated_rules`, `blast_radius` |
| Approval requests | `rule_message`, `tool_name`, tool input snapshot, approval audit row |
| Reads (events list, receipts) | `input_summary`, `rule_message`, `result_summary`, `blast_radius` |
| CLI hooks | tool input summary and error result summary, before journaling and upload |

Redact happens before truncation, so a credential cut by a length limit does not leave a prefix.
If redaction fails, the value is replaced with `[REDACTED:unavailable]`, never stored raw.
Kept as safe provenance: rule id, decision, hashes, request id, actor and session correlation.

Limitations: detection is pattern based (known token formats and `keyword=value`); an unlabelled
secret can pass. Rows written before this change may hold raw text. Exports return stored values
unchanged so hashes verify offline, so those older rows are exported as stored.

### Decision versus execution

`decision` is the policy outcome. `execution_status` (`success` / `error` / `timeout`) is filled only
when the hook reports the tool result; null means execution is unknown, not that it succeeded.

### Verify the chain

`GET /guard/verify/chain` and `GET /guard/events/audit/verify` need `platform.audit_log.view`.
Besides `valid`, read `evidence`: `none` (nothing to verify), `partial` (`unchained_rows` rows have no
chain fields) or `chained`. `valid: true` with `none` or `partial` is not full coverage.
`in_flight_rows` are accepted gateway rows not yet sealed.

### Every break, classified (#2839)

Verification walks the whole retained chain and does not stop at the first break. `valid` is
`false` while any break exists. The response adds:

- `breaks` (up to 200; `breaks_total` and `breaks_omitted` stay exact) with `id`, `ts`, `position`, and
  `kind`: `entry_hash_mismatch`, `link_mismatch` (previous_hash cleared mid-chain), `gap`
  (previous_hash names a row that is not retained: a deleted or missing row), `reorder` (previous_hash
  names a row that is not the immediate predecessor) or `unverifiable`.
- `classification` on each break: `known_post_seal_mutation` with `fields`, or `unexplained`. A hash
  mismatch is explained when blanking `session_id`, and/or any subset of `duration_ms`,
  `tokens_before`/`after`/`saved`, `cost_usd_before`/`after`, `result_summary`, `execution_status`,
  `blast_radius`, reproduces the stored hash (v2/v3 rows only; bounded work per row and per run, and
  rows past the bound stay `unexplained`). Every other break is `unexplained`.
- `explained_breaks` and `unexplained_breaks`. Zero unexplained means no tampering was detected,
  with N known historical defects. It does not mean the chain is intact: an explained break cannot tell a
  legitimate backfill from an edit of those same fields.
- `segments` (`from`, `to`, `rows`, `from_id`, `to_id`; newest 100) of rows whose hash and link both
  verify, `verified_rows`, and `verified_continuously_since` (start of the segment that reaches the
  newest row, or null).
- `?from_checkpoint=true` starts after the latest valid signed checkpoint head so an older break cannot
  mask later rows; `checkpoint_anchor` reports whether it was used and why not.

- `position_order_mismatch` (classification `link_consistent_order`, counted as explained): rows whose
  `(ts, id)` order disagrees with their hash links, for example two rows with the same `ts`. Rows wait
  (up to 64) for the row they link to, so they are verified in link order; the order that was verified is
  the one reported in `segments`. A reorder whose links do not close within that window stays
  `unexplained` (`reorder` / `gap`).
- Mutation field sets that already explained a row are tried first on later rows, so a long history with
  many known defects is classified quickly; only an unseen field set draws on the bounded exhaustive
  search.

Stored rows are never repaired or rewritten; the evidence stays as recorded.

### Verify an export

```sh
conduct audit verify export.ndjson --keys https://<api-host>/.well-known/conduct-audit-keys --require-checkpoint
```

Detects a modified row, a deleted row, a reordered row and a broken `previous_hash`. An empty export
or one with no chained rows fails. Without a signed checkpoint, removal of the chain tail cannot be
seen; use `--require-checkpoint`.

The command reports every break with its kind and classification, the verified segments and
"verified continuously since". It exits 1 on any break. With `--allow-known-defects` it exits 0 when
every break is a known post-seal mutation and prints that clearly; an unexplained break still exits 1.

### Retention, archive and legal hold

See `docs/reference/audit-retention.md`. Cleanup is off by default; legal holds
(`/guard/audit-retention/holds`, `guard.settings.edit`) stop archiving of held rows.

### Usage is append-only

PostToolUse usage (tokens, cost, duration, outcome, `result_summary`, `blast_radius`) arrives after the
event row is sealed, and those are hashed columns. `POST /guard/events/usage` therefore never writes
them onto the event. It inserts one row into `guard_event_usage` (unique per event, so a retry is a
no-op) and the sealed event row stays byte-for-byte as it was hashed. Each usage row carries
`event_entry_hash`, `previous_usage_hash` and `usage_hash` (sha256 over the canonical usage record, that
entry hash, the workspace, `recorded_at` and the previous usage hash). Usage rows therefore form their own
per-workspace chain bound to the sealed rows they describe; `GET /guard/events/audit/verify` reports it under
`usage` (`apps/api/app/modules/guard/audit_usage_verify.py`) without changing the event-chain `valid` flag. Because nothing changes a sealed row, chain
verification is unaffected by when usage arrives, including when newer rows already exist.

Readers show one logical event: activity and event detail, spend, budgets and the dashboard cost
fallback, adoption latency, and the trial spend views take usage from the usage row
(`apps/api/app/modules/guard/usage_fold.py`). Counts are unchanged (one row per event, no extra events).
Spend and budget totals equal what the former in-place write produced for the same inputs.

Exports (`/guard/events/export`, `/guard/events/feed`) keep the sealed values in the hashed columns, so
`conduct audit verify` still recomputes every `entry_hash` offline, and carry the appended usage in a
separate `usage` object (`null` when none was recorded; not part of the hash). Sum cost from `usage`
for hook events, not from the hashed columns. Rows whose usage was written in place before this change
keep the old values and are not rewritten; their historical mismatch remains.

Guard tests: `tests/guard/test_sealed_rows_append_only_2837.py` fails if any raw SQL sets a hashed
column on a sealed row, or if ORM code changes a hashed attribute of a sealed `GuardAuditEvent`.

### Known limitations

- Deleting the newest usage row is not detectable (nothing follows it); deleting or editing any earlier row, or
  changing the sealed event it is bound to, is reported.
- Audit retention does not yet archive or purge the usage row's `result_summary` / `blast_radius`.
