"""`conduct audit verify <export.ndjson>` — offline hash-chain check for audit exports (#2385, #2421).

Signed chain-head checkpoints (#2524 item 2): an export ends with an
``{"kind": "audit_checkpoint", checkpoint, keys}`` trailer. The signature is checked
(``audit_checkpoint.py``) and the export must reach the checkpoint's head and row_count,
which detects deletion of the chain's tail. Use ``--keys`` with the well-known endpoint
for keys that do not come from the export.

Each row is verified under its own ``hash_version`` (absent means 1). The API
writes the same hashes (``apps/api/app/modules/guard/audit_chain.py``)::

    v1: sha256(f"{ts}|{tool_call or ''}|{decision}|{previous_hash}")
    v2: sha256(canonical_json(every stored field except entry_hash and
               archive_segment_id) + previous_hash)

v1 ``ts`` is the exported ISO-8601 string verbatim. v2 canonical JSON is sorted
keys, no whitespace, UTF-8, timestamps as ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` (UTC),
values normalised by column type. Genesis ``previous_hash`` is ``""``. Rows with
no ``entry_hash`` are not part of the chain and are skipped. An export that
starts mid-chain is anchored on its first row's ``previous_hash``. A v1 -> v2
boundary links like any other row.

A row whose payload was archived (``archive_segment_id`` set and all of
``input_summary``/``result_summary``/``blast_radius`` null) cannot be rehashed
offline; its linkage is still checked and it is counted in ``linkage_only``.

Forks. Before #2518 (merged 2026-11-04T01:10:20Z) concurrent appends could make
two rows share one ``previous_hash`` while every ``entry_hash`` is individually
correct. A row that links to a hash an earlier row already claimed, has a valid
own hash, and where both rows predate that instant is reported as a *known append
race* (``known_append_races``), not as tampering. Anything else that fails to link
is BROKEN. The cutoff is a constant so the API and this verifier agree.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

_REQUIRED = ("id", "ts", "decision", "entry_hash")

# Must match apps/api/app/modules/guard/audit_chain.py (pinned by tests on both sides).
_TS_FIELDS = ("ts", "accepted_at", "finalized_at", "lease_expires_at")
_UUID_FIELDS = ("id", "workspace_id", "session_id", "request_id", "agent_identity_id")
_INT_FIELDS = ("tokens_before", "tokens_after", "tokens_saved", "duration_ms",
               "defense_score", "hash_version")
_FLOAT_FIELDS = ("cost_usd_before", "cost_usd_after")
_JSON_FIELDS = ("blast_radius", "evaluated_rules", "routing_meta")
_TEXT_FIELDS = (
    "clerk_user_id", "user_email", "ai_tool", "tool_call", "source", "provider", "model",
    "input_summary", "decision", "rule_id", "rule_message", "tool_use_id", "hook_session_id",
    "conductai_run_id", "conductai_workflow", "conductai_workflow_id", "os_info", "hostname",
    "execution_status", "result_summary", "previous_hash", "policy_hash", "goal_id",
    "goal_name", "share_token_hash", "route", "lifecycle_state",
    # Track B (#2545, flight-recorder usage provenance): hashed from day one so the
    # chain covers them the moment the columns exist; NULL (absent) until then.
    "usage_source", "usage_status",
)
HASHED_FIELDS = tuple(sorted(
    _TS_FIELDS + _UUID_FIELDS + _INT_FIELDS + _FLOAT_FIELDS + _JSON_FIELDS + _TEXT_FIELDS))
# v3 = v2 minus share_token_hash (written after sealing by the receipt-share flow).
HASHED_FIELDS_V3 = tuple(n for n in HASHED_FIELDS if n != "share_token_hash")
_PAYLOAD_FIELDS = ("input_summary", "result_summary", "blast_radius")
# Must match audit_chain.APPEND_RACE_FIXED_AT in the API.
APPEND_RACE_FIXED_AT = "2026-11-04T01:10:20.000000Z"
_FORK_WINDOW = 256


def compute_entry_hash(ts: str, tool_call: str | None, decision: str, previous_hash: str | None) -> str:
    """v1 hash."""
    return hashlib.sha256(f"{ts}|{tool_call or ''}|{decision}|{previous_hash or ''}".encode()).hexdigest()


def _format_ts(value) -> str:
    dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _uuid(value) -> str:
    try:
        return str(UUID(str(value)))
    except ValueError:
        return str(value)


def _normalise(name: str, value):
    if value is None:
        return None
    if name in _TS_FIELDS:
        return _format_ts(value)
    if name in _UUID_FIELDS:
        return _uuid(value)
    if name in _INT_FIELDS:
        return int(value)
    if name in _FLOAT_FIELDS:
        return float(value)
    if name in _JSON_FIELDS:
        return value
    return value if isinstance(value, str) else str(value)


def compute_entry_hash_v2(rec: dict, previous_hash: str, version: int = 2) -> str:
    """v2/v3 hash. Raises KeyError(<names>) if the export lacks a hashed field."""
    fields = HASHED_FIELDS_V3 if version >= 3 else HASHED_FIELDS
    missing = [n for n in fields if n not in rec]
    if missing:
        raise KeyError(", ".join(missing))
    record = {n: _normalise(n, rec[n]) for n in fields}
    record["previous_hash"] = previous_hash or ""
    body = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256((body + (previous_hash or "")).encode("utf-8")).hexdigest()


def _is_archived(rec: dict) -> bool:
    return bool(rec.get("archive_segment_id")) and all(rec.get(f) is None for f in _PAYLOAD_FIELDS)


def verify_lines(lines, *, allow_gaps: bool = False, checkpoint=None, keys=None,
                 require_checkpoint: bool = False, bundled_keys=None) -> dict:
    """Walk NDJSON lines past every break. Returns {ok, rows, chained, anchor, versions,
    linkage_only, known_append_races, checkpoint, broken, breaks, ...}.

    ``broken`` is the first break (kept for compatibility); ``breaks`` lists every break
    with its kind and classification (``audit_report.py``), ``segments`` the verified runs
    and ``explained_breaks`` / ``unexplained_breaks`` the counts. ``ok`` is False when any
    break exists.

    A signed chain-head checkpoint (export trailer, or ``checkpoint``) is verified
    after the chain walk: signature, then that the export reaches its head and
    row_count. ``keys`` (key_id -> {alg, public_key}) are the independently
    obtained verification keys; without them the keys bundled with the checkpoint are
    used and reported as untrusted.
    """
    from conduct_cli import audit_checkpoint as _checkpoint
    from conduct_cli import audit_report as _rep

    previous: str | None = None
    trailer = None  # (line_no, record) of the export's checkpoint trailer
    by_hash: dict = {}  # entry_hash -> chain position (None when unknown)
    first_pos = last_pos = None
    anchor = None
    rows = chained = linkage_only = 0
    versions: dict[int, int] = {}
    races: list[dict] = []
    children: dict[str, tuple[str, str]] = {}  # previous_hash -> (id, ts) of first child
    pending_gaps: dict[str, dict | None] = {}
    report = _rep.Report()

    def broken_result(**extra) -> dict:
        report.finish()
        return {"ok": False, "rows": rows, "chained": chained, "anchor": anchor, "versions": versions,
                "linkage_only": linkage_only, "known_append_races": races, "broken": _brief(report.first),
                **report.fields(), **extra}

    for line_no, rec, parse_error, displaced_from in _rep.link_ordered(lines):
        rows += 1
        if parse_error is not None:
            report.add_break(line_no, None, _rep.UNVERIFIABLE, f"invalid JSON: {parse_error}")
            report.close()
            continue
        if rec.get("kind") == _checkpoint.TRAILER_KIND and isinstance(rec.get("checkpoint"), dict):
            rows -= 1  # trailer, not an event
            trailer = (line_no, rec)
            continue
        if not rec.get("entry_hash"):
            continue  # not chained
        prev = rec.get("previous_hash") or ""
        position_now = chained + 1

        def unverifiable(reason: str) -> None:
            nonlocal previous, chained
            report.add_break(line_no, rec, _rep.UNVERIFIABLE, reason, position=position_now)
            report.close()
            previous, chained = rec["entry_hash"], chained + 1  # keep walking from the stored hash

        missing = [k for k in _REQUIRED if k not in rec]
        if missing:
            unverifiable(f"missing fields: {', '.join(missing)}")
            continue
        try:
            version = int(rec.get("hash_version") or 1)
        except (TypeError, ValueError):
            unverifiable(f"invalid hash_version: {rec.get('hash_version')!r}")
            continue
        if version == 1:
            expected = compute_entry_hash(rec["ts"], rec.get("tool_call"), rec["decision"], prev)
        elif version in (2, 3):
            if _is_archived(rec):
                expected = None  # payload archived: cannot rehash; linkage is checked below
                linkage_only += 1
            else:
                try:
                    expected = compute_entry_hash_v2(rec, prev, version)
                except KeyError as exc:
                    unverifiable(f"export lacks hashed field(s): {exc.args[0]}")
                    continue
                except (ValueError, TypeError) as exc:
                    unverifiable(f"unparseable field: {exc}")
                    continue
        else:
            unverifiable(f"unknown hash_version {version}")
            continue
        try:
            ts = _format_ts(rec["ts"])
        except (ValueError, TypeError) as exc:
            unverifiable(f"unparseable ts: {exc}")
            continue
        hash_ok = expected is None or rec["entry_hash"] == expected
        if not hash_ok:
            entry = report.add_break(line_no, rec, _rep.HASH_MISMATCH,
                                     "entry_hash does not match recomputed hash", position=position_now,
                                     expected=expected, actual=rec["entry_hash"])
            fields = _rep.explain_mismatch(rec, prev, version, compute_entry_hash_v2, report.budget, report.patterns)
            if fields:
                report.explain(entry, fields)
        link_ok = True
        prior = previous
        if previous is None:
            anchor = prev
        elif not allow_gaps and prev != previous:
            sibling = children.get(prev)
            if sibling is not None and ts < APPEND_RACE_FIXED_AT and sibling[1] < APPEND_RACE_FIXED_AT:
                races.append({"line": line_no, "id": rec.get("id"), "sibling_id": sibling[0], "ts": ts})
            else:
                link_ok = False
                kind = (_rep.LINK_MISMATCH if not prev else _rep.REORDER if prev in by_hash else _rep.GAP)
                entry = report.add_break(line_no, rec, kind, "previous_hash does not match prior row's entry_hash",
                                         position=position_now, expected=previous, actual=prev)
                if kind == _rep.GAP:
                    pending_gaps[prev] = entry if report.breaks and report.breaks[-1] is entry else None
        if rec["entry_hash"] in pending_gaps:  # a displaced row reappears later: gap -> reorder
            report.reclassify_gap(pending_gaps.pop(rec["entry_hash"]))
        if displaced_from is not None and prev == prior:
            order = report.add_break(line_no, rec, _rep.POSITION_ORDER,
                                     "file order differs from the verified hash-link order", position=displaced_from)
            report.explain(order, [], classification=_rep.LINK_CONSISTENT_ORDER)
        if hash_ok:
            report.verified(line_no, rec.get("id"), ts, new=not link_ok or previous is None)
        else:
            report.close()
        children.setdefault(prev, (str(rec.get("id")), ts))
        if len(children) > _FORK_WINDOW:
            del children[next(iter(children))]
        versions[version] = versions.get(version, 0) + 1
        position = rec.get("chain_position")
        if not isinstance(position, int) or isinstance(position, bool):
            position = chained + 1 if (anchor == "" and not allow_gaps) else None
        by_hash[rec["entry_hash"]] = position
        if position is not None:
            first_pos = position if first_pos is None else first_pos
            last_pos = position
        previous = rec["entry_hash"]
        chained += 1
    if chained == 0:
        if report.break_total:
            return broken_result()
        # Missing evidence is not a pass: an empty export, or one whose rows carry no chain
        # fields, verified nothing. (A signed checkpoint cannot rescue it: it has no rows to reach.)
        report.add_break(0, None, _rep.UNVERIFIABLE,
                         "no chained audit rows in the export: nothing was verified "
                         "(empty export, or only rows written before chaining)")
        return broken_result()
    if report.break_total:
        return broken_result(checkpoint={"status": "none", "reason": None, "trusted_keys": False})
    report.finish()
    result = {"ok": True, "rows": rows, "chained": chained, "anchor": anchor, "versions": versions,
              "linkage_only": linkage_only, "known_append_races": races, "broken": None,
              "checkpoint": {"status": "none", "reason": None, "trusted_keys": False}, **report.fields()}
    cp, bundled = checkpoint, {}
    cp_line = 0
    if cp is None and trailer is not None:
        cp_line, cp, bundled = trailer[0], trailer[1]["checkpoint"], trailer[1].get("keys") or {}

    def fail(reason: str, line: int = 0) -> None:
        entry = report.add_break(line, None, _rep.CHECKPOINT, reason)
        result.update(ok=False, broken=_brief(entry), breaks=report.breaks, breaks_total=report.break_total,
                      break_kinds=report.kinds, unexplained_breaks=report.unexplained)

    if cp is None:
        if require_checkpoint:
            fail("no signed checkpoint in the export (--require-checkpoint)")
        return result
    use_keys = keys if keys is not None else (bundled or bundled_keys or {})
    result["checkpoint"] = {"status": "invalid", "reason": None, "trusted_keys": keys is not None,
                            "row_count": cp.get("row_count"), "key_id": cp.get("key_id"), "alg": cp.get("alg"),
                            "ts": cp.get("ts")}
    try:
        outcome = _checkpoint.check(cp, use_keys, by_hash=by_hash, first_pos=first_pos, last_pos=last_pos)
        result["checkpoint"].update(outcome)
    except _checkpoint.CheckpointError as exc:
        result["checkpoint"].update(status=exc.status, reason=exc.reason)
        if not (exc.status == "unverifiable" and allow_gaps):
            fail("checkpoint: " + exc.reason, cp_line)
    return result


def _brief(entry: dict | None) -> dict | None:
    if entry is None:
        return None
    return {key: entry.get(key) for key in ("line", "id", "reason", "expected", "actual", "kind", "classification")}


def cmd_audit(args) -> None:
    from conduct_cli import audit_checkpoint as _checkpoint

    if getattr(args, "audit_command", None) == "feed":
        from conduct_cli.commands.audit_feed import cmd_audit_feed
        cmd_audit_feed(args)
        return
    if getattr(args, "audit_command", None) != "verify":
        print("Usage: conduct audit verify <export.ndjson> [--allow-gaps]\n"
              "       conduct audit feed [--since ISO] [--follow] [--output FILE]", file=sys.stderr)
        sys.exit(1)
    try:
        with Path(args.file).open(encoding="utf-8") as fh:
            keys, cp, bundled_keys = None, None, None
            if getattr(args, "keys", None):
                keys = _checkpoint.load_keys(args.keys)
            if getattr(args, "checkpoint", None):
                cp, bundled_keys = _checkpoint.load_bundle(args.checkpoint)
            result = verify_lines(fh, allow_gaps=args.allow_gaps, checkpoint=cp, keys=keys,
                                  bundled_keys=bundled_keys,
                                  require_checkpoint=getattr(args, "require_checkpoint", False))
    except OSError as exc:
        print(f"Cannot read {args.file}: {exc}", file=sys.stderr)
        sys.exit(1)
    except (_checkpoint.CheckpointError, ValueError) as exc:
        print(f"Cannot load checkpoint/keys: {getattr(exc, 'reason', exc)}", file=sys.stderr)
        sys.exit(1)
    if result["ok"]:
        start = "genesis" if result["anchor"] == "" else f"mid-chain (anchor {str(result['anchor'])[:12]}...)"
        mix = ", ".join(f"v{v}: {n}" for v, n in sorted(result["versions"].items())) or "none"
        print(f"OK: {result['rows']} rows, {result['chained']} chained ({mix}), chain verified from {start}")
        if result["linkage_only"]:
            print(f"Note: {result['linkage_only']} archived row(s) verified by linkage only "
                  "(payload fields were archived and cannot be rehashed offline).")
        _print_checkpoint(result["checkpoint"], bundled_only=not result["checkpoint"].get("trusted_keys"))
        if result["known_append_races"]:
            ids = ", ".join(str(r["id"]) for r in result["known_append_races"][:10])
            print(f"Note: {len(result['known_append_races'])} known append race fork(s) from before "
                  f"{APPEND_RACE_FIXED_AT[:10]} (concurrent writers linked to the same row; every entry "
                  f"hash is valid; not tampering): {ids}")
        return
    _print_breaks(result, allow_known=getattr(args, "allow_known_defects", False))


def _print_breaks(result: dict, *, allow_known: bool) -> None:
    b = result["broken"]
    print(f"BROKEN at line {b['line']} (id {b['id']}): {b['reason']}", file=sys.stderr)
    if b["expected"] is not None:
        print(f"  expected: {b['expected']}\n  actual:   {b['actual']}", file=sys.stderr)
    unexplained, explained = result["unexplained_breaks"], result["explained_breaks"]
    print(f"{result['breaks_total']} break(s): {unexplained} unexplained, {explained} explained "
          "(known post-seal mutations: session_id set or usage backfilled after sealing)", file=sys.stderr)
    for brk in result["breaks"]:
        tail = f" fields={','.join(brk['fields'])}" if brk["fields"] else ""
        print(f"  line {brk['line']} id {brk['id']} {brk['kind']} [{brk['classification']}]{tail}: "
              f"{brk['reason']}", file=sys.stderr)
    if result["breaks_omitted"]:
        print(f"  ... {result['breaks_omitted']} more break(s) not listed (counts above are exact)", file=sys.stderr)
    since = result.get("verified_continuously_since")
    print(f"Verified {result['verified_rows']} of {result['chained']} chained row(s) in "
          f"{result['segments_total']} segment(s)"
          + (f"; verified continuously since {since}." if since else "; the newest row is not verified."),
          file=sys.stderr)
    print("Evidence is reported as recorded; nothing was repaired or rewritten.", file=sys.stderr)
    if unexplained == 0 and result["checkpoint"].get("status") != "invalid" and allow_known:
        print(f"OK with known defects: no unexplained break; {explained} known historical defect(s) "
              "accepted by --allow-known-defects. No tampering was detected.")
        return
    sys.exit(1)


def _print_checkpoint(cp: dict, *, bundled_only: bool) -> None:
    status = cp.get("status")
    if status == "none":
        print("Note: no signed checkpoint in this export, so truncation of the chain tail cannot be "
              "detected. Pass --require-checkpoint to fail instead.")
    elif status == "not_covered":
        print(f"Note: checkpoint not applicable: {cp.get('reason')}")
    elif status == "valid":
        print(f"Checkpoint OK: signed {cp.get('alg')} head at row {cp.get('row_count')} "
              f"({cp.get('ts')}, key {cp.get('key_id')}) is reached by this export.")
    if status in ("valid", "not_covered") and bundled_only:
        print("Warning: verification keys came from the export itself. For independent trust pass "
              "--keys https://<api-host>/.well-known/conduct-audit-keys")


def register_audit(sub) -> None:
    audit_p = sub.add_parser("audit", help="Audit log tools (export verification, SIEM feed)")
    audit_sub = audit_p.add_subparsers(dest="audit_command")
    v = audit_sub.add_parser("verify", help="Verify the hash chain of an NDJSON audit export")
    v.add_argument("file", help="NDJSON file from `GET /guard/events/export` / Lens")
    v.add_argument("--allow-gaps", action="store_true",
                   help="Only recompute each row's hash; skip linkage (for decision/tool-filtered exports)")
    v.add_argument("--keys", help="Verification keys: file or https URL (the API's "
                   "/.well-known/conduct-audit-keys). Without it, keys bundled with the checkpoint are "
                   "used and reported as untrusted")
    v.add_argument("--checkpoint", help="JSON file holding a checkpoint (an audit feed page or "
                   "{checkpoint, keys}) to check instead of the export's trailer")
    v.add_argument("--allow-known-defects", action="store_true",
                   help="Exit 0 when every break is a known post-seal mutation (session_id or usage fields "
                   "changed after sealing). Any unexplained break still exits 1")
    v.add_argument("--require-checkpoint", action="store_true",
                   help="Fail when the export carries no signed checkpoint")
    from conduct_cli.commands.audit_feed import register_feed
    register_feed(audit_sub)
