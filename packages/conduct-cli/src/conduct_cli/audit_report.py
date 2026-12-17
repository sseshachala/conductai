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
from collections import deque

BREAKS_LIMIT = 200
SEGMENTS_LIMIT = 100
CLASSIFY_HASH_BUDGET = 100_000
SESSION_FIELDS = ("session_id",)
USAGE_FIELDS = ("duration_ms", "tokens_before", "tokens_after", "tokens_saved", "cost_usd_before",
                "cost_usd_after", "result_summary", "execution_status", "blast_radius")
HASH_MISMATCH = "entry_hash_mismatch"
LINK_MISMATCH = "link_mismatch"
GAP = "gap"
REORDER = "reorder"
UNVERIFIABLE = "unverifiable"
CHECKPOINT = "checkpoint"
KNOWN_MUTATION = "known_post_seal_mutation"
UNEXPLAINED = "unexplained"


def explain_mismatch(rec: dict, previous: str, version: int, compute, budget: list[int]):
    """Smallest set of known mutable fields whose blanking reproduces ``entry_hash``, else None."""
    if version < 2:
        return None
    names = [n for n in (*SESSION_FIELDS, *USAGE_FIELDS) if rec.get(n) is not None]
    for size in range(1, len(names) + 1):
        for blank in itertools.combinations(names, size):
            if budget[0] <= 0:
                return None
            budget[0] -= 1
            try:
                if compute({**rec, **{n: None for n in blank}}, previous, version) == rec.get("entry_hash"):
                    return sorted(blank)
            except (KeyError, ValueError, TypeError):
                return None
    return None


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

    def explain(self, entry: dict, fields: list[str]) -> None:
        entry.update(classification=KNOWN_MUTATION, fields=fields)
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
