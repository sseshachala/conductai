"""Constants for the offline Guard decision benchmark (#2686 PR C)."""
from pathlib import Path

BENCH_DIR = Path(__file__).parent
API_ROOT = BENCH_DIR.parents[1]
PACK_DIR = API_ROOT / "app" / "modules" / "guard" / "skill_packs"
BASELINE_PATH = BENCH_DIR / "baseline.json"
DOC_PATH = API_ROOT.parents[1] / "docs" / "modules" / "conductguard" / "decision_latency.md"

SCHEMA_VERSION = 1
WORKSPACE_ID = "00000000-0000-4000-8000-000000002686"

# Measurement shape. Each round is a full pass; the gate uses the best round
# per scenario so one noisy neighbour on a CI runner cannot fail the build.
WARMUP_ITERATIONS = 200
ROUNDS = 3
ROUND_SECONDS = 0.5  # target wall time per round per scenario; sets the iteration count
MIN_ITERATIONS = 30  # heavy paths (held streams, ~50 ms) get ~30 samples, so p99 is the max
MAX_ITERATIONS = 1500
STREAM_CHUNKS = 120

# Regression gate. See docs/modules/conductguard/decision_latency.md.
# 1. Relative: the calibration-normalised p50 may be at most this multiple of the
#    committed baseline's. p50 is used because p95/p99 on a shared machine are
#    dominated by scheduler noise (measured p95 was 5-10x p50 while other jobs
#    ran). Normalising by a fixed pure-Python workload removes most of the
#    CI-runner vs laptop speed difference.
RELATIVE_P50_FACTOR = 3.0
RELATIVE_NOISE_FLOOR_US = 150.0  # sub-150us deltas never fail the relative check
# 2. Absolute: p95 per scenario may not exceed its ceiling (microseconds).
#    Ceilings are 5-10x the worst p95 seen on a loaded laptop (see the doc), so
#    a slow shared runner passes while an accidental O(n^2) or per-call regex
#    compile does not.
CEILINGS_P95_US = {
    "hook_action_benign": 50_000.0,
    "hook_action_blocked": 100_000.0,
    "mcp_guard_check_benign": 50_000.0,
    "mcp_guard_check_blocked": 100_000.0,
    "gateway_prompt_benign": 250_000.0,
    "gateway_prompt_blocked": 400_000.0,
    "gateway_response_benign": 100_000.0,
    "gateway_response_blocked": 100_000.0,
    "stream_hold_benign": 500_000.0,
    "stream_hold_blocked": 500_000.0,
    "policy_compile_all_packs": 50_000.0,
}
