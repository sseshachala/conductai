"""Break collection for ``conduct audit verify`` (#2839): every break, classified, plus verified segments.

Mirrors apps/api/app/modules/guard/audit_chain_report.py (same kinds, same bounded
classification), so the API and an offline export report the same thing.

A hash mismatch is *explained* (``known_post_seal_mutation``) when blanking some of the
known mutable fields reproduces the stored ``entry_hash``: ``session_id`` (set after
sealing by hook ingest) and any subset of the usage fields (usage backfill). Only
non-null fields are tried, smallest set first, at most 2**10 hashes per row and
``CLASSIFY_HASH_BUDGET`` per run; rows past the budget stay ``unexplained``. An
explained break means those fields changed after sealing; it cannot tell a backfill from
a malicious edit of the same fields, and nothing is repaired or rewritten.
"""
from __future__ import annotations

import itertools
import json
from collections import deque

BREAKS_LIMIT = 200
SEGMENTS_LIMIT = 100
CLASSIFY_HASH_BUDGET = 100_000
PATTERN_LIMIT = 32
REORDER_WINDOW = 64
SESSION_FIELDS = ("session_id",)
USAGE_FIELDS = ("duration_ms", "tokens_before", "tokens_after", "tokens_saved", "cost_usd_before",
                "cost_usd_after", "result_summary", "execution_status", "blast_radius")
HASH_MISMATCH = "entry_hash_mismatch"
LINK_MISMATCH = "link_mismatch"
GAP = "gap"
REORDER = "reorder"
POSITION_ORDER = "position_order_mismatch"  # ts/id order disagrees with hash links; links verified
UNVERIFIABLE = "unverifiable"
CHECKPOINT = "checkpoint"
KNOWN_MUTATION = "known_post_seal_mutation"
LINK_CONSISTENT_ORDER = "link_consistent_order"
UNEXPLAINED = "unexplained"


def explain_mismatch(rec: dict, previous: str, version: int, compute, budget: list[int], patterns: dict):
    """Smallest set of known mutable fields whose blanking reproduces ``entry_hash``, else None.

    ``patterns`` maps blank-sets that explained an earlier row to their hit count; they are tried
    first and do not consume ``budget`` (the exhaustive-search hash counter).
    """
    if version < 2:
        return None
    names = [n for n in (*SESSION_FIELDS, *USAGE_FIELDS) if rec.get(n) is not None]
    present = set(names)

    def reproduces(blank) -> bool:
        try:
            return compute({**rec, **{n: None for n in blank}}, previous, version) == rec.get("entry_hash")
        except (KeyError, ValueError, TypeError):
            return False

    tried = set()
    known = [b for b in patterns if present.issuperset(b)]
    for blank in sorted(known, key=lambda b: -patterns[b])[:PATTERN_LIMIT]:
        tried.add(blank)
        if reproduces(blank):
            patterns[blank] += 1
            return sorted(blank)
    for size in range(1, len(names) + 1):
        for blank in itertools.combinations(names, size):
            if blank in tried:
                continue
            if budget[0] <= 0:
                return None
            budget[0] -= 1
            if reproduces(blank):
                patterns[blank] = patterns.get(blank, 0) + 1
                return sorted(blank)
    return None


def link_ordered(lines):
    """Yield ``(line_no, rec, error, displaced_from)`` with chained rows in hash-link order.

    A chained row whose ``previous_hash`` is not the head yet waits (at most ``REORDER_WINDOW``
    rows) for the row it links to, so a tie or near-tie on ts whose file order disagrees with
    the links is verified in link order and flagged (``displaced_from`` = its file position).
    Non-chained lines pass straight through. Mirrors ``ChainCollector.feed`` in the API.
    """
    waiting: dict[int, tuple] = {}
    by_prev: dict[str, list] = {}
    state = {"head": None, "max": 0, "n": 0}

    def emit(item):
        arrival, line_no, rec, prev = item
        displaced = arrival < state["max"]
        state["max"] = max(state["max"], arrival)
        state["head"] = rec["entry_hash"]
        return (line_no, rec, None, arrival if displaced else None)

    def take(arrival):
        item = waiting.pop(arrival)
        group = by_prev[item[3]]
        group.remove(item)
        if not group:
            del by_prev[item[3]]
        return item

    def release():
        while waiting and state["head"] in by_prev:
            yield emit(take(by_prev[state["head"]][0][0]))

    for line_no, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
            if not isinstance(rec, dict):
                raise ValueError("not an object")
        except ValueError as exc:
            yield (line_no, None, exc, None)
            continue
        if not rec.get("entry_hash") or rec.get("kind") == "audit_checkpoint":
            yield (line_no, rec, None, None)
            continue
        state["n"] += 1
        prev = rec.get("previous_hash") or ""
        item = (state["n"], line_no, rec, prev)
        if state["head"] is None or prev == state["head"]:
            yield emit(item)
            yield from release()
            continue
        waiting[state["n"]] = item
        by_prev.setdefault(prev, []).append(item)
        if len(waiting) > REORDER_WINDOW:
            yield emit(take(next(iter(waiting))))
            yield from release()
    while waiting:
        yield emit(take(next(iter(waiting))))
        yield from release()


class Report:
    def __init__(self):
        self.breaks: list[dict] = []
        self.break_total = 0
        self.kinds: dict[str, int] = {}
        self.explained = 0
        self.unexplained = 0
        self.first: dict | None = None
        self.segments: deque[dict] = deque(maxlen=SEGMENTS_LIMIT)
        self.segments_total = 0
        self.verified_rows = 0
        self.since: str | None = None
        self.budget = [CLASSIFY_HASH_BUDGET]
        self.patterns: dict = {}
        self._open: dict | None = None

    def add_break(self, line, rec, kind, reason, *, position=None, expected=None, actual=None, **extra) -> dict:
        entry = {"line": line, "id": (rec or {}).get("id"), "ts": (rec or {}).get("ts"), "position": position,
                 "kind": kind, "classification": UNEXPLAINED, "fields": [], "reason": reason,
                 "expected": expected, "actual": actual, **extra}
        self.break_total += 1
        self.unexplained += 1
        self.kinds[kind] = self.kinds.get(kind, 0) + 1
        self.first = self.first or entry
        if len(self.breaks) < BREAKS_LIMIT:
            self.breaks.append(entry)
        return entry

    def explain(self, entry: dict, fields: list[str], classification: str = KNOWN_MUTATION) -> None:
        entry.update(classification=classification, fields=fields)
        self.unexplained -= 1
        self.explained += 1

    def reclassify_gap(self, entry: dict | None) -> None:
        self.kinds[GAP] -= 1
        if not self.kinds[GAP]:
            del self.kinds[GAP]
        self.kinds[REORDER] = self.kinds.get(REORDER, 0) + 1
        if entry is not None:
            entry["kind"] = REORDER

    def close(self) -> None:
        if self._open is not None:
            self.segments.append(self._open)
            self.segments_total += 1
            self._open = None

    def verified(self, line, rec_id, ts, *, new: bool) -> None:
        if new or self._open is None:
            self.close()
            self._open = {"from": ts, "to": ts, "rows": 0, "from_id": rec_id, "to_id": rec_id, "from_line": line}
        self._open.update({"to": ts, "to_id": rec_id, "rows": self._open["rows"] + 1})
        self.verified_rows += 1

    def finish(self) -> None:
        self.since = self._open["from"] if self._open is not None else None
        self.close()

    def fields(self) -> dict:
        return {"breaks": self.breaks, "breaks_total": self.break_total,
                "breaks_omitted": self.break_total - len(self.breaks), "break_kinds": self.kinds,
                "explained_breaks": self.explained, "unexplained_breaks": self.unexplained,
                "segments": list(self.segments), "segments_total": self.segments_total,
                "segments_omitted": self.segments_total - len(self.segments),
                "verified_rows": self.verified_rows, "verified_continuously_since": self.since}
