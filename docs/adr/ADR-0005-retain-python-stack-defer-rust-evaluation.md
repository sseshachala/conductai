---
status: accepted
date: 2026-12-17
decision-makers:
  - Sudhi Seshachala (owner)
---

# ADR-0005: Retain FastAPI/Python, PostgreSQL, Redis and Next.js; defer Rust evaluation

Governs: story #2678 (E01-S01). Measurements:
[performance baseline](../architecture/performance-baseline.md).

## Context

The platform extends existing modules rather than being rewritten. An optional
bounded Rust prototype (for example for the CLI scanner or a decision hot
path) has been raised. This ADR records the stack decision, the module
boundaries to extend safely, the measured baseline, and the criteria that would
justify a prototype.

### Module boundaries and shared ownership

| Component | Responsibility | Primary location | Shared contracts it owns |
|---|---|---|---|
| FastAPI API | Platform routers, Guard, identity/federation, telemetry, runtime (compiler, DSL, executor) | `apps/api/app/` (`modules/guard`, `modules/auth`, `modules/telemetry`, `guard/`, `runtime/`) | HTTP API, RBAC permission names, policy and capability vocabulary |
| Worker | Redis-queue run execution and background alerts | `apps/api/app/worker.py`, `modules/guard/alert_worker.py` | Run lifecycle, queue payloads |
| PostgreSQL | System of record: workspaces, policies, audit chain, runs | Alembic migrations in `apps/api/alembic/` | Schema; one paired hand-written migration per model change |
| Redis | Run queue, rate-limit and short-lived state (`noeviction`) | `render.yaml`, worker | Queue format |
| Next.js console | Authenticated UI and public pages | `apps/web/` | Typed API clients, UI states |
| CLI | Installation discovery, local scan, hooks, tool setup, policy sync | `packages/conduct-cli/` | Versioned scan report schema, CLI to API sync contract |

Ownership rules that already hold and are retained: one owner per shared
contract, migration chain and lockfile; Guard decisions evaluate through one
policy engine across hook, MCP and gateway surfaces (ADR-0001); consumers use
versioned contracts rather than reaching into another component's internals.

### Measured baseline (summary)

Single Apple M5 laptop, Python 3.11, noisy; see the baseline for method and
limits.

- Decision overhead p95: hook/MCP 0.4 to 1.5 ms, gateway prompt gate 2.7 ms,
  response gate 0.8 ms, held 120-chunk stream 11 to 13 ms. Throughput
  400 to 3,400 decisions/s per thread.
- Gateway process high-water mark 309 MB (LiteLLM preloaded) against the
  512 MB limit; API without LiteLLM 171 MB.
- CLI `scan` cold start about 90 ms, `--help` about 400 ms; 51.5 MB venv
  including test extras.
- Upstream model latency (hundreds of ms to seconds) dwarfs decision overhead.

## Decision

1. Retain FastAPI/Python, PostgreSQL, Redis and Next.js as the platform stack.
   Extend the existing modular boundaries above; no rewrite is assumed.
2. Defer a Rust prototype. The measured hot paths do not currently justify one.
3. Adopt the criteria below as the gate for reopening the question.

### Adopt criteria for a bounded Rust prototype

A prototype may start only when **at least one** condition is measured with
`scripts/perf_baseline` / `scripts/guard_bench` on the production-like
configuration (Linux, deployed instance size), reproduced on two runs, and
Python-side optimisation (caching, precompiled matchers, C-extension matchers,
process split) has been attempted or ruled out:

| Trigger | Threshold (proposed; owner to confirm) |
|---|---|
| Decision latency | p95 of any enforcement-path decision (prompt gate, hook, MCP) exceeds **25 ms** on the production-like rule set, or the p95 added to a non-streaming gateway call exceeds **5%** of its end-to-end p95. About 9x current prompt-gate p95. |
| Streaming hold | p95 of held-stream gating exceeds **100 ms** for a typical reply. |
| Memory | Gateway process high-water mark exceeds **400 MB** (about 78% of the 512 MB limit) with one worker, or a second worker is required and does not fit. |
| Throughput | A single worker cannot sustain the agreed target decisions/s at the above p95 and horizontal scale-out is more expensive than a native component. |
| Packaging/startup | CLI cold start for a hook invocation exceeds **500 ms** p50, or a Python-free single-binary install becomes a distribution requirement. |

Prototype guardrails: scope to one hot path behind a stable interface (a
library called through a narrow FFI or a local sidecar), reuse the existing
benchmark scenarios and policy fixtures as the acceptance test, require at
least a **2x** improvement on the triggering metric, identical decisions on
the shared fixtures, no new trust boundary, and a documented fallback to the
Python implementation. Prototype work is an optional follow-up and does not
block the local scan beta.

## Alternatives considered

### Rewrite hot paths or the CLI in Rust now

Measured overhead is already small relative to upstream latency, and the CLI
`scan` starts in under 100 ms. A rewrite would duplicate policy semantics
across two languages and add a second build and release chain with no measured
benefit.

### Replace PostgreSQL or Redis

No measured limit was reached, and RLS, the audit chain and Alembic depend on
PostgreSQL. Not reconsidered here.

### Split into services now

Module boundaries are enforced in code ownership without a network hop. A
split adds latency and operations cost; revisit only on a measured trigger.

## Consequences

### Positive

- No rewrite risk; effort stays on product behaviour.
- Reproducible baseline and explicit thresholds make a later Rust decision
  evidence-based.

### Negative

- The 512 MB gateway limit remains a real constraint (about 309 MB measured
  high-water on macOS) and caps workers at one.
- Python remains the floor for CLI install size and start-up.
- Baseline is from one laptop; Linux and deployed numbers are still required
  before the thresholds are final.

## Implementation evidence

- `scripts/perf_baseline/run.py`, `scripts/perf_baseline/constants.py`
- `apps/api/scripts/guard_bench/` and `.github/workflows/guard-latency.yml`
- [`docs/architecture/performance-baseline.md`](../architecture/performance-baseline.md)

## Follow-up triggers

- Any adopt-criteria threshold is crossed.
- A deployed-environment baseline (Linux, real instance sizes, authenticated
  load, hook round trip) differs materially from the laptop numbers.
- A new distribution requirement (for example a no-Python install) is accepted.
