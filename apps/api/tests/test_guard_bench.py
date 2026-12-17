"""Tests for the offline Guard decision benchmark harness (#2686 PR C)."""
from __future__ import annotations

import copy
import json

import pytest

from scripts.guard_bench import constants as C
from scripts.guard_bench import stats
from scripts.guard_bench.report import render_doc


def _result(p50=100.0, p95=200.0):
    return {"p50_us": p50, "p95_us": p95, "p99_us": p95, "mean_us": p50, "decisions_per_sec": 1.0, "samples": 10}


def _run(p50=100.0, p95=200.0, cal=1000.0):
    return {"calibration_us": cal, "scenarios": {n: _result(p50, p95) for n in C.CEILINGS_P95_US}}


def test_percentile_nearest_rank():
    data = list(map(float, range(1, 101)))
    assert stats.percentile(data, 50) == 50.0
    assert stats.percentile(data, 95) == 95.0
    assert stats.percentile(data, 99) == 99.0
    with pytest.raises(ValueError):
        stats.percentile([], 50)


def test_summarize_reports_throughput():
    out = stats.summarize([1000.0] * 10)  # 1 ms each
    assert out["p50_us"] == 1000.0 and out["decisions_per_sec"] == 1000.0


def test_gate_passes_when_equal_to_baseline():
    assert stats.check_budgets(_run(), _run()) == []


def test_gate_fails_over_absolute_ceiling():
    name = next(iter(C.CEILINGS_P95_US))
    cur = _run()
    cur["scenarios"][name]["p95_us"] = C.CEILINGS_P95_US[name] + 1
    problems = stats.check_budgets(cur, None)
    assert len(problems) == 1 and "exceeds ceiling" in problems[0]


def test_gate_fails_on_relative_regression():
    cur = _run(p50=100.0 * C.RELATIVE_P50_FACTOR * 3 + 1000)
    assert any("baseline" in p for p in stats.check_budgets(cur, _run()))


def test_gate_normalises_for_slower_machine():
    base = _run(p50=1000.0, cal=1000.0)
    slow = _run(p50=2500.0, cal=2000.0)  # 2x slower machine, 1.25x slower code
    assert stats.check_budgets(slow, base) == []


def test_relative_check_ignores_sub_noise_floor_changes():
    base = _run(p50=10.0)
    cur = _run(p50=10.0 * C.RELATIVE_P50_FACTOR + C.RELATIVE_NOISE_FLOOR_US / 2)
    assert stats.check_budgets(cur, base) == []


def test_gate_fails_when_scenario_missing_or_unbaselined():
    cur = _run()
    del cur["scenarios"][next(iter(cur["scenarios"]))]
    assert any("missing" in p for p in stats.check_budgets(cur, _run()))
    base = _run()
    del base["scenarios"][next(iter(base["scenarios"]))]
    assert any("not in the committed baseline" in p for p in stats.check_budgets(_run(), base))


def test_gate_fails_for_scenario_without_ceiling():
    cur = _run()
    cur["scenarios"]["brand_new_path"] = _result()
    assert any("no absolute ceiling" in p for p in stats.check_budgets(cur, None))


def test_best_round_picks_lowest_p95():
    assert stats.best_round([_result(p95=9), _result(p95=3), _result(p95=5)])["p95_us"] == 3


def test_baseline_covers_every_ceiling_and_passes_its_own_gate():
    baseline = json.loads(C.BASELINE_PATH.read_text())
    assert set(baseline["scenarios"]) == set(C.CEILINGS_P95_US)
    assert stats.check_budgets(copy.deepcopy(baseline), baseline) == []


def test_committed_doc_matches_generator():
    baseline = json.loads(C.BASELINE_PATH.read_text())
    assert C.DOC_PATH.read_text() == render_doc(baseline), (
        "run: python -m scripts.guard_bench.run --write-doc"
    )


def test_baseline_pack_versions_match_seeded_packs():
    from scripts.guard_bench.scenarios import load_packs, pack_versions
    baseline = json.loads(C.BASELINE_PATH.read_text())
    assert baseline["pack_versions"] == pack_versions(load_packs()), (
        "packs changed; refresh with --update-baseline --write-doc"
    )


def test_every_scenario_takes_its_intended_decision():
    """Each path really blocks / releases / withholds as its name says."""
    from scripts.guard_bench import scenarios as S

    packs = S.load_packs()
    with S.offline_policy_engine(S.build_rules(packs, "proxy")):
        scen, validators, _ = S.build_scenarios(packs)
        assert set(scen) == set(C.CEILINGS_P95_US) == set(validators)
        for name, fn in scen.items():
            assert validators[name](fn()), name
