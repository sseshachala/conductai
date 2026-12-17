"""Whole-chain verification that reports every break (#2839).

``ChainWalker`` stops at the first failure. ``ChainCollector`` walks the entire retained
chain instead, never raises on a bad row, and returns:

* every break (capped at ``BREAKS_LIMIT`` detail rows; counts stay exact),
* a classification of hash mismatches,
* the verified segments (runs of rows whose hash and link both check out).

Classification. A row whose ``entry_hash`` does not match is *explained* when recomputing
its hash with some of the known mutable fields blanked reproduces the stored hash. Those
fields were written after the row was sealed (``MUTABLE_GROUPS``):

* ``session``: ``session_id`` (set by hook ingest after sealing; fixed in #2838),
* ``usage``: any subset of ``USAGE_FIELDS`` (usage backfill; tail rows fixed in #2838).

Search is bounded: only non-null mutable fields are tried (at most 2**9 = 512 hashes per
row, smallest field set first), and a global ``CLASSIFY_HASH_BUDGET`` caps the work for a
whole walk. Rows past the budget stay ``unexplained``. Only v2/v3 rows are classified.

An explained break means "the sealed value of these fields was blank and they were
changed afterwards". It cannot tell a legitimate backfill from a malicious edit of the
same fields, and it never repairs or rewrites history: the evidence stays as recorded.
"""
from __future__ import annotations

import hashlib
import itertools
import json
from collections import OrderedDict, deque
from typing import Any, Mapping

from app.modules.guard.audit_chain import (
    ChainWalker, _APPEND_RACE_FIXED_AT_TS, _FORK_WINDOW, canonical_record, expected_hash,
    format_ts, hash_version_of,
)

BREAKS_LIMIT = 200
SEGMENTS_LIMIT = 100
CLASSIFY_HASH_BUDGET = 100_000
PATTERN_LIMIT = 32
SEEN_WINDOW = 50_000
PENDING_GAP_WINDOW = 1_000
REORDER_WINDOW = 64

SESSION_FIELDS = ("session_id",)
USAGE_FIELDS = ("duration_ms", "tokens_before", "tokens_after", "tokens_saved", "cost_usd_before",
                "cost_usd_after", "result_summary", "execution_status", "blast_radius")
MUTABLE_GROUPS = {"session": SESSION_FIELDS, "usage": USAGE_FIELDS}

HASH_MISMATCH = "entry_hash_mismatch"
LINK_MISMATCH = "link_mismatch"  # previous_hash cleared (empty) mid-chain
GAP = "gap"  # previous_hash names a row that is not in the retained chain (deleted/missing)
REORDER = "reorder"  # previous_hash names a row that is not the immediate predecessor
POSITION_ORDER = "position_order_mismatch"  # ts/id order disagrees with hash links; links verified
UNVERIFIABLE = "unverifiable"  # row cannot be rehashed (bad field, unknown hash_version)
KNOWN_MUTATION = "known_post_seal_mutation"
LINK_CONSISTENT_ORDER = "link_consistent_order"
UNEXPLAINED = "unexplained"


class MutationPatterns:
    """Blank-sets that already explained a row, tried first on the next mismatch.

    Post-seal mutations come from a few code paths, so a walk meets the same field sets over
    and over. Trying known sets first costs at most ``PATTERN_LIMIT`` hashes per row and does
    not draw on the exhaustive-search budget; only an unseen set is searched exhaustively.
    """

    def __init__(self, limit: int = PATTERN_LIMIT):
        self.limit = limit
        self.hits: dict[tuple[str, ...], int] = {}

    def candidates(self, names: set[str]) -> list[tuple[str, ...]]:
        known = [blank for blank in self.hits if names.issuperset(blank)]
        return sorted(known, key=lambda blank: -self.hits[blank])[: self.limit]

    def record(self, blank: tuple[str, ...]) -> None:
        self.hits[blank] = self.hits.get(blank, 0) + 1
        if len(self.hits) > 4 * self.limit:
            del self.hits[min(self.hits, key=self.hits.get)]


def explain_mismatch(row: Mapping[str, Any], stored_previous: str, budget: list[int],
                     patterns: MutationPatterns | None = None) -> list[str] | None:
    """Smallest set of known mutable fields whose blanking reproduces ``entry_hash``, else None.

    ``budget`` is a one-element counter of exhaustive-search hashes left. Sets in ``patterns``
    are tried first and do not consume it.
    """
    version = hash_version_of(row)
    if version < 2:
        return None
    record = canonical_record({**row, "previous_hash": stored_previous}, version)
    names = [name for name in (*SESSION_FIELDS, *USAGE_FIELDS) if record.get(name) is not None]
    target = row.get("entry_hash")

    def reproduces(blank: tuple[str, ...]) -> bool:
        body = {**record, **{name: None for name in blank}}
        text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256((text + stored_previous).encode("utf-8")).hexdigest() == target

    tried: set[tuple[str, ...]] = set()
    for blank in (patterns.candidates(set(names)) if patterns else ()):
        tried.add(blank)
        if reproduces(blank):
            patterns.record(blank)
            return sorted(blank)
    for size in range(1, len(names) + 1):
        for blank in itertools.combinations(names, size):
            if blank in tried:
                continue
            if budget[0] <= 0:
                return None
            budget[0] -= 1
            if reproduces(blank):
                if patterns is not None:
                    patterns.record(blank)
                return sorted(blank)
    return None


class ChainCollector(ChainWalker):
    """Walk rows fed in (ts, id) order and collect every break instead of raising."""

    def __init__(self, previous: str = "", *, breaks_limit: int = BREAKS_LIMIT,
                 segments_limit: int = SEGMENTS_LIMIT, classify_budget: int = CLASSIFY_HASH_BUDGET):
        super().__init__(previous)
        self.breaks_limit = breaks_limit
        self.breaks: list[dict] = []
        self.break_total = 0
        self.kind_counts: dict[str, int] = {}
        self.explained_breaks = 0
        self.unexplained_breaks = 0
        self.segments: deque[dict] = deque(maxlen=segments_limit)
        self.segments_total = 0
        self.verified_rows = 0
        self._open: dict | None = None
        self._budget = [classify_budget]
        self._patterns = MutationPatterns()
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._pending_gaps: OrderedDict[str, dict | None] = OrderedDict()
        self._first = True
        self._since: str | None = None
        self._arrivals = 0
        self._max_arrival = 0
        self._waiting: dict[int, tuple[int, Mapping[str, Any]]] = {}
        self._by_prev: dict[str, list[tuple[int, Mapping[str, Any]]]] = {}
        self.first_break_ts: str | None = None  # the row's own ts.isoformat(), as broken_at always was
        self._raw_ts: Any = None

    # -- bookkeeping ---------------------------------------------------------
    def _record(self, kind: str, row: Mapping[str, Any], ts: str, **extra) -> tuple[dict, bool]:
        """Count a break; keep its detail while under the cap. Returns (entry, kept)."""
        entry = {"id": str(row.get("id")), "ts": ts, "position": self.chained + 1, "kind": kind,
                 "classification": UNEXPLAINED, "fields": [], **extra}
        self.break_total += 1
        raw = self._raw_ts
        self.first_break_ts = self.first_break_ts or (raw.isoformat() if hasattr(raw, "isoformat") else ts)
        self.unexplained_breaks += 1
        self.kind_counts[kind] = self.kind_counts.get(kind, 0) + 1
        kept = len(self.breaks) < self.breaks_limit
        if kept:
            self.breaks.append(entry)
        return entry, kept

    def _close(self) -> None:
        if self._open is not None:
            self.segments.append(self._open)
            self.segments_total += 1
            self._open = None

    def _extend(self, row_id: str, ts: str, new: bool) -> None:
        if new or self._open is None:
            self._close()
            self._open = {"from": ts, "to": ts, "rows": 0, "from_id": row_id, "to_id": row_id}
        self._open.update({"to": ts, "to_id": row_id, "rows": self._open["rows"] + 1})
        self.verified_rows += 1

    @property
    def verified_continuously_since(self) -> str | None:
        """Start of the verified segment that runs to the newest row, if there is one."""
        return self._since if self._open is None else self._open["from"]

    def finish(self) -> list[dict]:
        while self._waiting:
            self._emit(self._take(next(iter(self._waiting))))
            self._release()
        if self._open is not None:
            self._since = self._open["from"]
        self._close()
        return list(self.segments)

    # -- feed ----------------------------------------------------------------
    def feed(self, row: Mapping[str, Any]) -> None:
        """Take the next row in (ts, id) order.

        A row whose ``previous_hash`` is not yet the chain head waits (at most ``REORDER_WINDOW``
        rows) for the row it links to. Rows are then verified in hash-link order, so a tie or
        near-tie on ts whose id order disagrees with the links is not a break in the chain;
        it is reported as an explained ``position_order_mismatch``. Rows that never find their
        predecessor are verified as they arrive and reported as gap/reorder/link breaks.
        """
        if not row.get("entry_hash"):
            return
        self._arrivals += 1
        item = (self._arrivals, row)
        if (row.get("previous_hash") or "") == self.previous:
            self._emit(item)
            self._release()
            return
        self._waiting[self._arrivals] = item
        self._by_prev.setdefault(row.get("previous_hash") or "", []).append(item)
        if len(self._waiting) > REORDER_WINDOW:
            self._emit(self._take(next(iter(self._waiting))))
            self._release()

    def _take(self, arrival: int) -> tuple[int, Mapping[str, Any]]:
        item = self._waiting.pop(arrival)
        siblings = self._by_prev[item[1].get("previous_hash") or ""]
        siblings.remove(item)
        if not siblings:
            del self._by_prev[item[1].get("previous_hash") or ""]
        return item

    def _release(self) -> None:
        while self._waiting and self.previous in self._by_prev:
            self._emit(self._take(self._by_prev[self.previous][0][0]))

    def _emit(self, item: tuple[int, Mapping[str, Any]]) -> None:
        arrival, row = item
        displaced = arrival < self._max_arrival
        self._max_arrival = max(self._max_arrival, arrival)
        self._feed_one(row, arrival if displaced else None)

    def _feed_one(self, row: Mapping[str, Any], displaced_from: int | None) -> None:  # noqa: C901
        prior = self.previous
        self._raw_ts = row.get("ts")
        stored_prev = row.get("previous_hash") or ""
        try:
            ts = format_ts(row["ts"])
        except (ValueError, TypeError, KeyError):
            ts = str(row.get("ts"))
        try:
            expected = expected_hash(row, stored_prev)
        except (ValueError, TypeError, KeyError) as exc:
            self._close()
            self._record(UNVERIFIABLE, row, ts, detail=f"unverifiable row: {type(exc).__name__}")
            self.previous, self.chained = row["entry_hash"], self.chained + 1
            return
        hash_ok = row["entry_hash"] == expected
        if not hash_ok:
            entry, _ = self._record(HASH_MISMATCH, row, ts)
            fields = explain_mismatch(row, stored_prev, self._budget, self._patterns)
            if fields:
                self.unexplained_breaks -= 1
                self.explained_breaks += 1
                entry["classification"], entry["fields"] = KNOWN_MUTATION, fields
            elif self._budget[0] <= 0:
                entry["detail"] = "classification budget exhausted"
        link_ok = stored_prev == self.previous
        if not link_ok:
            sibling = self._children.get(stored_prev)
            if sibling is not None and ts < _APPEND_RACE_FIXED_AT_TS and sibling[1] < _APPEND_RACE_FIXED_AT_TS:
                self.known_append_races.append({"id": str(row.get("id")), "ts": ts,
                                                "sibling_id": sibling[0], "previous_hash": stored_prev})
                link_ok = True
            elif not stored_prev:
                self._record(LINK_MISMATCH, row, ts, previous_hash=stored_prev)
            elif stored_prev in self._seen:
                self._record(REORDER, row, ts, previous_hash=stored_prev)
            else:
                entry, kept = self._record(GAP, row, ts, previous_hash=stored_prev)
                self._pending_gaps[stored_prev] = entry if kept else None
                if len(self._pending_gaps) > PENDING_GAP_WINDOW:
                    self._pending_gaps.popitem(last=False)
        # A displaced row reappears later: its entry_hash resolves an earlier "gap" into a reorder.
        pending = self._pending_gaps.pop(row["entry_hash"], False)
        if pending is not False:
            self.kind_counts[GAP] -= 1
            if not self.kind_counts[GAP]:
                del self.kind_counts[GAP]
            self.kind_counts[REORDER] = self.kind_counts.get(REORDER, 0) + 1
            if pending is not None:
                pending["kind"] = REORDER
        if hash_ok:
            self._extend(str(row.get("id")), ts, new=not link_ok or self._first)
        else:
            self._close()
        if displaced_from is not None and stored_prev == prior:
            entry, _ = self._record(POSITION_ORDER, row, ts, position=displaced_from,
                                    detail="ts/id order differs from the verified hash-link order")
            self.unexplained_breaks -= 1
            self.explained_breaks += 1
            entry["classification"] = LINK_CONSISTENT_ORDER
        self._first = False
        self._children.setdefault(stored_prev, (str(row.get("id")), ts))
        if len(self._children) > _FORK_WINDOW:
            del self._children[next(iter(self._children))]
        self._seen[row["entry_hash"]] = None
        if len(self._seen) > SEEN_WINDOW:
            self._seen.popitem(last=False)
        self.previous = row["entry_hash"]
        self.chained += 1


# Response fields added by #2839; shared by both verify routes.
REPORT_KEYS = ("breaks", "breaks_total", "breaks_omitted", "break_kinds", "explained_breaks",
               "unexplained_breaks", "segments", "segments_total", "segments_omitted", "verified_rows",
               "verified_continuously_since", "checkpoint_anchor")


def report_view(result: Mapping[str, Any]) -> dict:
    defaults = {"breaks": [], "segments": [], "break_kinds": {}, "checkpoint_anchor": None}
    return {key: result.get(key, defaults.get(key, 0 if key.endswith(("total", "omitted", "breaks", "rows"))
                                                  else None)) for key in REPORT_KEYS}
