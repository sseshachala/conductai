"""Owner-run parity check: raw path versus rollup path for one workspace (#2682).

    python -m app.modules.guard.adoption_metrics_rollup_parity <workspace_uuid> [weeks]

Prints the sections that differ (names only, never values) and exits 1 on any difference or when the rollup
is not ready. Latency is raw on both paths and is not compared.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.modules.guard.adoption_metrics import compute_adoption_metrics

IGNORED = ("data_source", "latency", "window")


def differing_sections(db, workspace_id, weeks: int = 8, as_of=None) -> list[str] | None:
    """None when the rollup is not ready (it fell back to raw); else the names of sections that differ."""
    # Pin one instant for both paths: live events landing between the two computations would otherwise
    # show up as a false difference in the window counts.
    as_of = as_of or datetime.now(timezone.utc).replace(microsecond=0)
    raw = compute_adoption_metrics(db, workspace_id, weeks=weeks, as_of=as_of, use_rollup=False)
    rolled = compute_adoption_metrics(db, workspace_id, weeks=weeks, as_of=as_of, use_rollup=True)
    if rolled["data_source"] != "rollup":
        return None
    return sorted(k for k in raw if k not in IGNORED and raw[k] != rolled[k])


if __name__ == "__main__":
    import sys

    from app.core.database import SessionLocal
    import app.main  # noqa: F401 - register mappers

    session = SessionLocal()
    try:
        from app.core.workspace_context import set_workspace_rls
        set_workspace_rls(session, sys.argv[1])
        diff = differing_sections(session, sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 8)
    finally:
        session.close()
    if diff is None:
        print("rollup not ready for this workspace")
        sys.exit(1)
    print("parity OK" if not diff else "differing sections: " + ", ".join(diff))
    sys.exit(1 if diff else 0)
