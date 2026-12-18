"""Per-request phase timing sink for the gateway prompt gate.

The gate sets a sink for the duration of one threadpool call; lower layers
(policy loading, redaction, source evaluation) add their elapsed milliseconds
to it. Outside a gate the helpers are no-ops, so engine callers elsewhere pay
nothing. Timings only; no request content is recorded.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar

_sink: ContextVar[dict | None] = ContextVar("guard_phase_timings", default=None)


@contextmanager
def collect():
    """Install a fresh sink; yields the dict that fills as phases complete."""
    sink: dict = {}
    token = _sink.set(sink)
    try:
        yield sink
    finally:
        _sink.reset(token)


def add(key: str, started: float) -> None:
    """Add (now - started) ms, ``started`` from time.perf_counter(), to ``key``."""
    sink = _sink.get()
    if sink is not None:
        sink[key] = sink.get(key, 0.0) + (time.perf_counter() - started) * 1000.0


@contextmanager
def timed(key: str):
    started = time.perf_counter()
    try:
        yield
    finally:
        add(key, started)
