# Performance baseline

Reproducible latency, throughput, memory and packaging baseline for the hot
paths of the current platform. Input to
[ADR-0005](../adr/ADR-0005-retain-python-stack-defer-rust-evaluation.md).
Story #2678 (E01-S01). Technical measurements only.

## Reproduce

```bash
export DATABASE_URL=<local test database>    # api section only; never a shared or production database
export ENCRYPTION_KEY=<any 32-byte test value>
python scripts/perf_baseline/run.py \
  --api-python apps/api/.venv/bin/python \
  --cli-python <cli venv>/bin/python \
  --scratch-home <scratch dir>                # HOME is forced here; never use a real home
  [--section decision|api|cli|all]
```

| Section | What it does | Network |
|---|---|---|
| `decision` | Runs `apps/api/scripts/guard_bench` (#2686) and returns its raw results. | none |
| `api` | Starts `uvicorn app.main:app` with one worker (`WEB_CONCURRENCY=1`, `AUTH_MODE=development`, local only), with and without `GATEWAY_PRELOAD_LITELLM`. Records RSS idle, sampled RSS under 3,000 `/health` requests at concurrency 16, and the process high-water mark (`ru_maxrss` via `wait4`). | 127.0.0.1 only |
| `cli` | Source and venv size, and cold-start wall time of `conduct --help` and `conduct scan` (cwd = empty dir), 7 runs each, scratch `HOME`, `PYTHONDONTWRITEBYTECODE=1`. | none |

Constants live in `scripts/perf_baseline/constants.py`.

## Environment of the recorded run

| Item | Value |
|---|---|
| Date | 2026-12-17 |
| Machine | Apple M5, 10 cores, 16 GB, macOS (Darwin 25.5.0 arm64) |
| API Python | 3.11.15 (matches `apps/api/Dockerfile`, `python:3.11-slim`) |
| CLI Python | 3.15.3 (the available scratch venv; the CLI supports >=3.9) |
| Repo state | `origin/main` at 5dc5dec1 plus this change |
| Load | Developer laptop with other jobs running (load average about 8 on 10 cores). Treat absolute numbers as an upper bound for a quiet machine; the Guard gate normalises for machine speed. |

Linux/Render numbers were **not** measured here (see Limitations).

## Guard decision (server-side decision overhead, single thread)

Decision step only: the production matchers and compiled rules run unchanged;
network, database and audit writes are replaced with in-memory stand-ins. 181
agent-persona and 33 proxy-persona rules (all seeded packs). Best of 3 rounds.

| Scenario | p50 us | p95 us | p99 us | decisions/s |
|---|---:|---:|---:|---:|
| Gateway prompt gate, ~1.9 KB, benign | 2,255 | 2,702 | 2,868 | 433 |
| Gateway prompt gate, credential, blocked | 2,394 | 2,854 | 3,165 | 406 |
| Gateway response gate, ~3 KB, benign | 588 | 760 | 886 | 1,623 |
| Gateway response gate, blocked | 579 | 725 | 907 | 1,662 |
| Hook action gate, benign | 274 | 418 | 539 | 3,441 |
| Hook action gate, blocked | 876 | 1,457 | 1,843 | 1,035 |
| MCP `guard_check`, benign | 281 | 461 | 648 | 3,227 |
| MCP `guard_check`, blocked | 874 | 1,358 | 1,711 | 1,067 |
| Policy compile, all packs | 334 | 598 | 834 | 2,588 |
| Streamed reply held and checked, ~120 chunks, benign | 8,503 | 10,893 | 12,749 | 112 |
| Streamed reply held, withheld | 8,778 | 12,636 | 14,453 | 106 |

The quieter reference run committed with the benchmark
([`decision_latency.md`](../modules/conductguard/decision_latency.md)) has the
same shape (prompt gate p95 about 6.6 ms on its calibration, stream hold p95
about 15 ms); run-to-run spread on a shared machine is roughly 2x. The CI gate
(`.github/workflows/guard-latency.yml`) enforces ceilings and a calibrated
relative check.

**Gateway pre-dispatch overhead.** The gateway adds, before the upstream call,
the prompt gate (about 2.3 ms p50 / 2.7 ms p95 for a 1.9 KB prompt) and, after
it, the response gate (about 0.6 ms p50). Held streaming adds the full stream
hold (about 8.5 ms p50 for 120 chunks) because the reply is checked before
release. Upstream model latency is hundreds of milliseconds to seconds, so
decision overhead is on the order of 1% of an end-to-end gateway call or less.

**Hook round trip.** Hook and MCP decision compute is 0.3 to 0.9 ms p50. A
real hook round trip adds CLI process start (see CLI below), TLS and network
to the API, and the database/audit edges excluded here. That total depends on
network and deployment and was **not** measured locally; it needs a
deployed-environment run (open item).

## API process memory and throughput (one worker, local)

| Profile | Startup | RSS idle (`ps`) | RSS sampled peak under load (`ps`) | **High-water mark (`ru_maxrss`)** | `/health` p50 / p95 | `/health` rps |
|---|---:|---:|---:|---:|---:|---:|
| API only | 4.6 s | 44 MB | 62 MB | **171 MB** | 20 / 54 ms | 561 |
| Gateway profile (LiteLLM preloaded) | 7.6 s | 154 MB | 161 MB | **309 MB** | 19 / 46 ms | 680 |
| `import app.main` only | n/a | n/a | n/a | **143 MB** | n/a | n/a |

Notes:

- macOS compresses idle pages, so `ps` RSS under-reports (idle values vary
  27 to 154 MB between runs). Use the **high-water mark** column. It matches the
  `render.yaml` comment (about 136 MB app plus about 130 MB LiteLLM): 171 MB
  and 309 MB measured against the 512 MB gateway limit leave 40% headroom for
  the one-worker gateway and show why a second worker (about 530 MB idle on
  Linux per that comment) does not fit.
- `/health` is a trivial endpoint; its rps is a floor on framework and server
  overhead with 16 concurrent clients on one worker, not application
  throughput. Authenticated endpoints that touch PostgreSQL are bounded by the
  database, not the interpreter.
- Four to five cold-start seconds are dominated by import time, including
  `import app.main` pulling the guard, runtime and routers.

## CLI packaging and cold start

| Metric | Value |
|---|---|
| Package version measured | conduct-cli 0.23.0 source tree |
| Python source (`conduct_cli`) | 1.25 MB |
| Runtime dependencies | pyyaml, rich, psutil, packaging, tomlkit, cryptography (+ tomli below 3.11) |
| Venv site-packages (23 packages incl. test extras) | 51.5 MB |
| `conduct --help` cold start, p50 (min to max) | 395 ms (246 to 484 ms) |
| `conduct scan` in an empty dir, p50 (min to max) | 89 ms (86 to 116 ms) |

`conduct scan` is faster than `--help` because it dispatches before
authenticated startup, update check and migration (see
[local scan](../reference/local-scan.md)). The CLI has no `--version` flag
(`conduct --version` exits 2), so `--help` stands in for the cold-start
measurement of argument parsing. The first run after venv creation was one
outlier at about 2.2 s (cold bytecode and file cache); the script reports
min/p50/max so this is visible. Wheel and API container image sizes were not
measured in this run.

## Limitations and open items

- Single laptop, shared with other jobs; no Linux/Render run. The
  deployed-memory claim rests on `render.yaml` comments plus macOS high-water
  marks that agree with them, not on a Linux measurement.
- No authenticated-endpoint load test (needs seeded data and a database
  sized like production); `/health` only. `scripts/stress_gateway.py` exists
  for deployed gateway runs against a real profile and must be run by an
  authorized operator.
- No end-to-end hook round trip, no wheel size, no container image size.
- Decision numbers are offline and exclude database, audit and network.
