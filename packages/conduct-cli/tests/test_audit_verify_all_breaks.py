"""`conduct audit verify` reports every break, classifies them and lists verified segments (#2839)."""
import argparse
import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from conduct_cli import audit_report
from conduct_cli.commands.audit import HASHED_FIELDS_V3, cmd_audit, compute_entry_hash_v2, verify_lines


def _chain(count, sealed_blank=None):
    """``sealed_blank`` {index: fields}: sealed with those fields blank, stored with values (post-seal mutation)."""
    rows, previous = [], ""
    for i in range(count):
        rec = {name: None for name in HASHED_FIELDS_V3}
        rec.update(id=str(uuid.UUID(int=i + 1)), ts=f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}.000000Z", decision="allowed",
                   tool_call=f"t{i}", hash_version=3, previous_hash=previous, duration_ms=10 + i,
                   tokens_before=100, result_summary=f"r{i}", session_id=str(uuid.UUID(int=500 + i)))
        sealed = {**rec, **{name: None for name in (sealed_blank or {}).get(i, ())}}
        rec["entry_hash"] = previous = compute_entry_hash_v2(sealed, previous, 3)
        rows.append(rec)
    return rows


def _lines(rows):
    return [json.dumps(r) for r in rows]


def _args(path, **kw):
    return argparse.Namespace(audit_command="verify", file=str(path), allow_gaps=False,
                              allow_known_defects=kw.get("allow_known_defects", False))


def test_continues_past_first_break_and_reports_all():
    rows = _chain(8)
    rows[2] = {**rows[2], "tool_call": "evil"}
    rows[5] = {**rows[5], "decision": "blocked"}
    res = verify_lines(_lines(rows))
    assert not res["ok"] and res["broken"]["line"] == 3
    assert [b["line"] for b in res["breaks"]] == [3, 6] and res["unexplained_breaks"] == 2
    assert [s["rows"] for s in res["segments"]] == [2, 2, 2] and res["verified_rows"] == 6
    assert res["verified_continuously_since"] == "2026-12-01T00:00:06.000000Z"


def test_verified_continuously_since_is_the_tail_segment():
    rows = _chain(6)
    rows[1] = {**rows[1], "tool_call": "evil"}
    res = verify_lines(_lines(rows))
    assert res["verified_continuously_since"] == "2026-12-01T00:00:02.000000Z"


def test_session_id_and_usage_mutations_are_explained():
    rows = _chain(4, {1: ("session_id",), 2: ("session_id", "duration_ms", "result_summary")})
    res = verify_lines(_lines(rows))
    assert res["explained_breaks"] == 2 and res["unexplained_breaks"] == 0
    assert [b["fields"] for b in res["breaks"]] == [["session_id"], ["duration_ms", "result_summary", "session_id"]]
    assert {b["classification"] for b in res["breaks"]} == {"known_post_seal_mutation"}


def test_other_changes_are_unexplained_even_with_known_fields_blank():
    rows = _chain(2, {0: ("session_id",)})
    rows[0] = {**rows[0], "decision": "blocked"}
    res = verify_lines(_lines(rows))
    assert res["unexplained_breaks"] == 1 and res["breaks"][0]["classification"] == "unexplained"


def test_gap_link_mismatch_reorder_and_unverifiable_kinds():
    rows = _chain(5)
    gap = verify_lines(_lines(rows[:2] + rows[3:]))
    assert [b["kind"] for b in gap["breaks"]] == ["gap"] and [s["rows"] for s in gap["segments"]] == [2, 2]
    far = _chain(90)
    far.append(far.pop(1))  # displaced beyond the reorder window
    assert set(verify_lines(_lines(far))["break_kinds"]) <= {"reorder", "gap"}
    assert verify_lines(_lines(far))["unexplained_breaks"] >= 1
    dup = _chain(4)
    clone = {**dup[1], "id": str(uuid.UUID(int=900))}
    clone["entry_hash"] = compute_entry_hash_v2(clone, clone["previous_hash"], 3)
    dup.append(clone)
    assert [b["kind"] for b in verify_lines(_lines(dup))["breaks"]] == ["reorder"]
    cleared = _chain(3)
    cleared[1] = {**cleared[1], "previous_hash": ""}
    cleared[1]["entry_hash"] = compute_entry_hash_v2(cleared[1], "", 3)
    assert verify_lines(_lines(cleared))["breaks"][0]["kind"] == "link_mismatch"
    bad = _chain(3)
    bad[1] = {**bad[1], "hash_version": 9}
    res = verify_lines(_lines(bad))
    assert res["breaks"][0]["kind"] == "unverifiable" and res["verified_rows"] == 2


def test_break_list_is_capped_with_exact_counts(monkeypatch):
    monkeypatch.setattr(audit_report, "BREAKS_LIMIT", 3)
    rows = [{**r, "decision": "blocked"} for r in _chain(10)]
    res = verify_lines(_lines(rows))
    assert len(res["breaks"]) == 3 and res["breaks_total"] == 10 and res["breaks_omitted"] == 7


def test_exit_codes_and_allow_known_defects(tmp_path, capsys):
    rows = _chain(4, {1: ("session_id",)})
    explained = tmp_path / "explained.ndjson"
    explained.write_text("\n".join(_lines(rows)) + "\n")
    with pytest.raises(SystemExit) as exc:
        cmd_audit(_args(explained))
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "0 unexplained, 1 explained" in err and "fields=session_id" in err and "nothing was repaired" in err
    cmd_audit(_args(explained, allow_known_defects=True))  # exits 0
    out = capsys.readouterr().out
    assert out.startswith("OK with known defects") and "No tampering was detected" in out
    rows[3] = {**rows[3], "decision": "blocked"}
    unexplained = tmp_path / "unexplained.ndjson"
    unexplained.write_text("\n".join(_lines(rows)) + "\n")
    with pytest.raises(SystemExit) as exc:
        cmd_audit(_args(unexplained, allow_known_defects=True))
    assert exc.value.code == 1
    assert "1 unexplained, 1 explained" in capsys.readouterr().err


def test_clean_export_still_ok(tmp_path, capsys):
    path = tmp_path / "ok.ndjson"
    path.write_text("\n".join(_lines(_chain(3))) + "\n")
    cmd_audit(_args(path))
    res = verify_lines(_lines(_chain(3)))
    assert res["ok"] and res["breaks_total"] == 0 and res["verified_continuously_since"]
    assert capsys.readouterr().out.startswith("OK: 3 rows, 3 chained")


def test_tie_with_swapped_file_order_and_consistent_links_is_explained():
    rows = _chain(6)
    rows[2], rows[3] = rows[3], rows[2]
    res = verify_lines(_lines(rows))
    assert [b["kind"] for b in res["breaks"]] == ["position_order_mismatch"]
    assert res["breaks"][0]["classification"] == "link_consistent_order"
    assert (res["explained_breaks"], res["unexplained_breaks"]) == (1, 0)
    assert [s["rows"] for s in res["segments"]] == [6]


def test_link_inconsistent_swap_is_unexplained():
    rows = _chain(6)
    rows[2] = {**rows[2], "previous_hash": "f" * 64}
    rows[2]["entry_hash"] = compute_entry_hash_v2(rows[2], "f" * 64, 3)
    rows[1], rows[2] = rows[2], rows[1]
    assert verify_lines(_lines(rows))["unexplained_breaks"] >= 1


def test_known_mutation_patterns_are_reused_beyond_the_exhaustive_budget(monkeypatch):
    monkeypatch.setattr(audit_report, "CLASSIFY_HASH_BUDGET", 600)
    blank = ("session_id", "duration_ms", "tokens_before", "result_summary")
    rows = _chain(30, {i: blank for i in range(30)})
    res = verify_lines(_lines(rows))
    assert res["explained_breaks"] == 30 and res["unexplained_breaks"] == 0
