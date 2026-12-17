## Data protection and audit evidence

Operator reference for Guard redaction, chain verification, export verification and retention.
This describes engineering controls. It makes no certification or compliance claim.

### Redaction coverage

Credentials are replaced with `[REDACTED:<label>]` before they are stored or returned. The server
redacts even when a client already did (`apps/api/app/modules/guard/audit_redaction.py`).

| Path | Fields redacted |
| --- | --- |
| Hook ingest (`POST /guard/events`) | `input_summary` (after base64url decode), `rule_message`, `tool_call`, `blast_radius`, `evaluated_rules` |
| Hook usage backfill (`POST /guard/events/usage`) | `result_summary`, `blast_radius` |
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

### Verify an export

```sh
conduct audit verify export.ndjson --keys https://<api-host>/.well-known/conduct-audit-keys --require-checkpoint
```

Detects a modified row, a deleted row, a reordered row and a broken `previous_hash`. An empty export
or one with no chained rows fails. Without a signed checkpoint, removal of the chain tail cannot be
seen; use `--require-checkpoint`.

### Retention, archive and legal hold

See `docs/reference/audit-retention.md`. Cleanup is off by default; legal holds
(`/guard/audit-retention/holds`, `guard.settings.edit`) stop archiving of held rows.

### Known limitation

Usage backfill after a hook finishes rewrites hashed columns. It re-seals the row only when it is
still the chain tail. If another event was appended first, the row stays changed and the chain
reports a break at it (a warning `guard.events.usage_backfill_on_sealed_row` is logged).
