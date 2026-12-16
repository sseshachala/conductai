"""Pin a published Gateway profile on installed agents.

Brain blocks refuse to run without a published Gateway profile pinned on the
workflow (#2170), so an agent installed without one cannot run its model
steps. ``--gateway-profile`` accepts a profile id, cond_code or name, or
``auto`` for the workspace's only published profile.
"""
from __future__ import annotations

import sys

from conduct_cli import api
from conduct_cli.commands.shared import RED, RESET

AUTO = "auto"


def resolve(server: str, workspace_id: str, hdrs: dict, value: str) -> dict:
    """Return the published profile ``value`` names; exit with a clear error otherwise."""
    profiles = api.req("GET", f"{server}/workspaces/{workspace_id}/gateway-profiles-v2", hdrs) or []
    published = [p for p in profiles if p.get("status") == "published"]
    if value == AUTO:
        if len(published) == 1:
            return published[0]
        _fail(
            "no published Gateway profile in this workspace" if not published
            else "several published Gateway profiles; pass one with --gateway-profile",
            published,
        )
    for p in published:
        if value in (p.get("id"), p.get("cond_code"), p.get("name")):
            return p
    _fail(f"no published Gateway profile matches {value!r}", published)
    raise AssertionError("unreachable")


def pin(server: str, hdrs: dict, workflow_id: str, profile_id: str) -> None:
    api.req("PUT", f"{server}/workflows/{workflow_id}", hdrs, {"gateway_profile_id": profile_id})


def _fail(reason: str, published: list[dict]) -> None:
    print(f"{RED}Gateway profile: {reason}.{RESET}", file=sys.stderr)
    for p in published:
        print(f"  {p.get('name')}  cond_code={p.get('cond_code')}  id={p.get('id')}", file=sys.stderr)
    sys.exit(1)
