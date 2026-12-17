"""#2839: the chain walk reports every break, classifies hash mismatches, and lists verified segments."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.modules.guard import audit_chain_report as report
from app.modules.guard.audit_chain import compute_v1, compute_v3
from app.modules.guard.audit_chain_report import ChainCollector

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def build_chain(count: int, *, start: str = "", tie: tuple[int, int] | None = None) -> list[dict]:
    rows, previous = [], start
    for i in range(count):
        row = {"id": str(uuid.UUID(int=i + 1)), "ts": (T0 + timedelta(seconds=i)).isoformat(),
               "workspace_id": str(uuid.UUID(int=999)), "decision": "allowed", "tool_call": f"t{i}",
               "hash_version": 3, "previous_hash": previous, "duration_ms": 12 + i,
               "tokens_before": 100, "tokens_after": 60, "result_summary": f"r{i}",
               "session_id": str(uuid.UUID(int=500 + i))}
        if tie and i == tie[1]:
            row["ts"] = rows[tie[0]]["ts"]
        row["entry_hash"] = previous = compute_v3(row)
        rows.append(row)
    return rows


def walk(rows, **kw) -> ChainCollector:
    collector = ChainCollector(**kw)
    for row in rows:
        collector.feed(row)
    collector.finish()
    return collector


def test_intact_chain_has_one_segment_and_no_breaks():
    c = walk(build_chain(5))
    assert c.break_total == 0 and c.unexplained_breaks == 0 and c.explained_breaks == 0
    assert [(s["rows"], s["from_id"]) for s in c.segments] == [(5, str(uuid.UUID(int=1)))]
    assert c.verified_continuously_since == c.segments[0]["from"] == "2026-12-01T00:00:00.000000Z"


def test_walk_continues_past_break_and_reports_every_break():
    rows = build_chain(8)
    rows[2] = {**rows[2], "tool_call": "tampered"}
    rows[5] = {**rows[5], "decision": "blocked"}
    c = walk(rows)
    assert [b["position"] for b in c.breaks] == [3, 6]
    assert {b["kind"] for b in c.breaks} == {"entry_hash_mismatch"}
    assert c.unexplained_breaks == 2
    assert [(s["rows"]) for s in c.segments] == [2, 2, 2]
    assert c.verified_rows == 6


def test_session_id_set_after_sealing_is_explained():
    rows = build_chain(3)
    sealed = {**rows[1], "session_id": None}
    sealed["entry_hash"] = compute_v3(sealed)
    rows[1] = sealed  # sealed without session_id ...
    rows[2] = {**rows[2], "previous_hash": sealed["entry_hash"]}
    rows[2]["entry_hash"] = compute_v3(rows[2])
    rows[1] = {**sealed, "session_id": str(uuid.UUID(int=77))}  # ... then session_id written afterwards
    c = walk(rows)
    assert c.break_total == 1 and c.explained_breaks == 1 and c.unexplained_breaks == 0
    assert c.breaks[0]["classification"] == "known_post_seal_mutation"
    assert c.breaks[0]["fields"] == ["session_id"]


def test_usage_backfill_subset_and_session_are_explained():
    rows = build_chain(2)
    sealed = {**rows[0], "session_id": None, "duration_ms": None, "tokens_after": None, "result_summary": None}
    sealed["entry_hash"] = compute_v3(sealed)
    rows[0] = {**rows[0], "entry_hash": sealed["entry_hash"]}
    c = walk(rows[:1])
    assert c.breaks[0]["fields"] == ["duration_ms", "result_summary", "session_id", "tokens_after"]
    assert c.unexplained_breaks == 0


def test_other_field_change_is_unexplained_even_with_known_fields_blank():
    rows = build_chain(1)
    sealed = {**rows[0], "session_id": None}
    sealed["entry_hash"] = compute_v3(sealed)
    rows[0] = {**rows[0], "entry_hash": sealed["entry_hash"], "decision": "blocked"}
    c = walk(rows)
    assert c.unexplained_breaks == 1 and c.breaks[0]["classification"] == "unexplained"


def test_link_mismatch_when_previous_hash_cleared_mid_chain():
    rows = build_chain(3)
    rows[1] = {**rows[1], "previous_hash": ""}
    rows[1]["entry_hash"] = compute_v3(rows[1])
    rows[2] = {**rows[2], "previous_hash": rows[1]["entry_hash"]}
    rows[2]["entry_hash"] = compute_v3(rows[2])
    c = walk(rows)
    assert [b["kind"] for b in c.breaks] == ["link_mismatch"]
    assert [s["rows"] for s in c.segments] == [1, 2]
    assert c.verified_continuously_since == c.segments[-1]["from"]


def test_deleted_row_is_a_gap_and_chain_resumes():
    rows = build_chain(5)
    del rows[2]
    c = walk(rows)
    assert [(b["kind"], b["position"]) for b in c.breaks] == [("gap", 3)]
    assert c.unexplained_breaks == 1 and [s["rows"] for s in c.segments] == [2, 2]


def test_tie_with_swapped_order_and_consistent_links_is_explained_not_a_break_in_the_chain():
    rows = build_chain(6, tie=(2, 3))  # same ts: (ts, id) order may disagree with the hash links
    rows[2], rows[3] = rows[3], rows[2]
    c = walk(rows)
    assert [b["kind"] for b in c.breaks] == ["position_order_mismatch"]
    assert c.breaks[0]["classification"] == "link_consistent_order"
    assert (c.explained_breaks, c.unexplained_breaks) == (1, 0)
    assert [s["rows"] for s in c.segments] == [6] and c.verified_rows == 6


def test_adjacent_swap_with_distinct_ts_follows_the_links_too():
    rows = build_chain(5)
    rows[1], rows[2] = rows[2], rows[1]
    c = walk(rows)
    assert (c.explained_breaks, c.unexplained_breaks) == (1, 0) and c.verified_rows == 5


def test_real_reorder_with_broken_links_stays_unexplained():
    rows = build_chain(90)
    moved = rows.pop(1)  # displaced further than the reorder window
    rows.append(moved)
    c = walk(rows)
    assert c.unexplained_breaks >= 1 and c.explained_breaks == 0
    assert set(c.kind_counts) <= {"reorder", "gap"} and c.kind_counts


def test_swapped_pair_whose_links_do_not_close_is_unexplained():
    rows = build_chain(6)
    rows[2] = {**rows[2], "previous_hash": "f" * 64}
    rows[2]["entry_hash"] = compute_v3(rows[2])
    rows[1], rows[2] = rows[2], rows[1]
    c = walk(rows)
    assert c.unexplained_breaks >= 1


def test_row_linking_to_an_earlier_row_is_a_reorder():
    rows = build_chain(4)
    dup = {**rows[1], "id": str(uuid.UUID(int=900)), "ts": (T0 + timedelta(seconds=10)).isoformat()}
    dup["entry_hash"] = compute_v3(dup)
    c = walk([*rows, dup])
    assert [b["kind"] for b in c.breaks] == ["reorder"]


def test_unverifiable_row_is_reported_and_walk_continues():
    rows = build_chain(3)
    rows[1] = {**rows[1], "hash_version": 9}
    c = walk(rows)
    assert [b["kind"] for b in c.breaks] == ["unverifiable"] and c.unexplained_breaks == 1


def test_legacy_v1_rows_are_not_classified():
    ts = T0.isoformat()
    h = compute_v1(ts, "t", "allowed", "")
    ok = {"id": str(uuid.UUID(int=1)), "ts": ts, "tool_call": "t", "decision": "allowed",
          "previous_hash": "", "entry_hash": h, "hash_version": 1}
    bad = {**ok, "id": str(uuid.UUID(int=2)), "entry_hash": "0" * 64, "previous_hash": h}
    c = walk([ok, bad])
    assert c.unexplained_breaks == 1 and c.verified_rows == 1


def test_break_detail_is_capped_but_counts_are_exact():
    rows = build_chain(30)
    rows = [{**r, "decision": "blocked"} for r in rows]
    c = walk(rows, breaks_limit=5)
    assert len(c.breaks) == 5 and c.break_total == 30 and c.unexplained_breaks == 30


def test_segments_are_capped_keeping_the_newest():
    rows = build_chain(21)
    for i in range(1, 21, 2):
        rows[i] = {**rows[i], "decision": "blocked"}
    c = walk(rows, segments_limit=3)
    assert len(c.segments) == 3 and c.segments_total == 11
    assert c.segments[-1]["to_id"] == rows[-1]["id"]


def test_classification_budget_bounds_work_and_stays_unexplained():
    rows = build_chain(3)
    rows = [{**r, "duration_ms": 1} for r in rows]
    c = walk(rows, classify_budget=0)
    assert c.unexplained_breaks == 3 and c.breaks[0]["detail"] == "classification budget exhausted"


def test_known_fields_cover_the_production_mutations():
    assert set(report.USAGE_FIELDS) == {"duration_ms", "tokens_before", "tokens_after", "tokens_saved",
                                        "cost_usd_before", "cost_usd_after", "result_summary",
                                        "execution_status", "blast_radius"}


def _v1_chain(count: int, tie: tuple[int, int]) -> list[dict]:
    """Production shape (#2839 follow-up): hash_version 1 rows, two sharing one ts."""
    rows, previous = [], ""
    for i in range(count):
        ts = (T0 + timedelta(seconds=i)).isoformat()
        if i == tie[1]:
            ts = rows[tie[0]]["ts"]
        row = {"id": str(uuid.UUID(int=i + 1)), "ts": ts, "tool_call": "__guard_load_incident",
               "decision": "allowed", "previous_hash": previous, "hash_version": 1}
        row["entry_hash"] = previous = compute_v1(ts, row["tool_call"], "allowed", previous)
        rows.append(row)
    return rows


def test_production_shaped_v1_tie_swapped_by_id_is_explained():
    rows = _v1_chain(500, tie=(419, 420))
    rows[419]["id"], rows[420]["id"] = rows[420]["id"], rows[419]["id"]  # id tiebreak puts the later link first
    ordered = sorted(rows, key=lambda r: (r["ts"], r["id"]))
    assert ordered[419]["entry_hash"] != rows[419]["entry_hash"] or ordered != rows
    c = walk(ordered)
    assert c.unexplained_breaks == 0 and c.verified_rows == 500
    assert [b["kind"] for b in c.breaks] == ["position_order_mismatch"]


def test_known_patterns_classify_many_rows_after_the_exhaustive_budget_is_spent():
    blank = ("session_id", "duration_ms", "tokens_before", "result_summary")
    rows, previous = [], ""
    for i in range(40):
        row = {"id": str(uuid.UUID(int=i + 1)), "ts": (T0 + timedelta(seconds=i)).isoformat(),
               "decision": "allowed", "tool_call": f"t{i}", "hash_version": 3, "previous_hash": previous,
               "duration_ms": 5, "tokens_before": 1, "tokens_after": 1, "tokens_saved": 1,
               "result_summary": "r", "session_id": str(uuid.UUID(int=900 + i))}
        previous = compute_v3({**row, **{name: None for name in blank}})
        rows.append({**row, "entry_hash": previous})
    c = walk(rows, classify_budget=400)
    assert (c.explained_breaks, c.unexplained_breaks) == (40, 0)
