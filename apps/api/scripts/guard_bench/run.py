"""Run the offline Guard decision benchmark.

    cd apps/api && python -m scripts.guard_bench.run --check
    python -m scripts.guard_bench.run --update-baseline --write-doc
"""
from __future__ import annotations

import argparse
import json
import platform
import sys

from . import constants as C
from . import stats
from .report import render_doc


def measure() -> dict:
    from . import scenarios as S

    packs = S.load_packs()
    with S.offline_policy_engine(S.build_rules(packs, "proxy")):
        scen, validators, meta = S.build_scenarios(packs)
        results: dict[str, dict] = {}
        for name, fn in scen.items():
            if not validators[name](fn()):
                raise RuntimeError(f"scenario {name} did not take its intended decision")
        calibration = stats.calibrate()
        for name, fn in scen.items():
            probe = stats.time_calls(fn, 2, 3)
            iters = int(min(C.MAX_ITERATIONS, max(C.MIN_ITERATIONS, C.ROUND_SECONDS * 1e6 / (sum(probe) / len(probe)))))
            warm = min(C.WARMUP_ITERATIONS, max(2, iters // 5))
            rounds = [stats.summarize(stats.time_calls(fn, warm, iters)) for _ in range(C.ROUNDS)]
            results[name] = stats.best_round(rounds)
    return {
        "schema_version": C.SCHEMA_VERSION,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "calibration_us": calibration,
        "pack_versions": S.pack_versions(packs),
        "workload": meta,
        "scenarios": results,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="fail if budgets are exceeded")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--write-doc", action="store_true")
    ap.add_argument("--out", help="write the raw results JSON here")
    args = ap.parse_args(argv)

    current = measure()
    if args.out:
        open(args.out, "w").write(json.dumps(current, indent=2, sort_keys=True) + "\n")
    for name, r in current["scenarios"].items():
        print(f"{name:30s} p50={r['p50_us']:9.1f}us p95={r['p95_us']:9.1f}us "
              f"p99={r['p99_us']:9.1f}us {r['decisions_per_sec']:10.1f}/s")
    if args.update_baseline:
        C.BASELINE_PATH.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
        print(f"baseline written: {C.BASELINE_PATH}")
    baseline = json.loads(C.BASELINE_PATH.read_text()) if C.BASELINE_PATH.exists() else None
    if args.write_doc and baseline:
        C.DOC_PATH.write_text(render_doc(baseline))
        print(f"doc written: {C.DOC_PATH}")
    if args.check:
        problems = stats.check_budgets(current, baseline)
        for p in problems:
            print(f"REGRESSION: {p}", file=sys.stderr)
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
