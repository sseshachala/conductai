"""Per-surface capability declarations stay true to the code (#2686).

Each test pins one declared claim to the code that backs it, so changing the
behaviour without updating ``surface_capabilities.py`` (and the generated
coverage document) fails here.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from app.core.config import Settings
from app.modules.guard import surface_capabilities as SC
from app.modules.guard import surface_capability_constants as C
from app.modules.guard.approval_constants import SURFACE_CLIENT_WAIT_SEC
from app.modules.guard.pep_registry import PEP_CAPABILITIES

API_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = API_ROOT.parents[1]
GUARD_DIR = API_ROOT / "app/modules/guard"


def test_declarations_are_valid():
    SC.validate()


def test_every_catalog_client_and_pep_is_declared():
    catalog = json.loads((REPO_ROOT / "config/tool_catalog.json").read_text())
    declared = {s.catalog_id for s in SC.SURFACES if s.catalog_id}
    assert {t["id"] for t in catalog["tools"]} == declared
    assert {s.pep for s in SC.SURFACES} == set(PEP_CAPABILITIES)


def test_only_surfaces_with_a_client_wait_declare_waiting():
    waiting = {s.id for s in SC.SURFACES if s.capabilities["approval"].mode == C.WAITS}
    assert waiting == set(SURFACE_CLIENT_WAIT_SEC)
    for surface_id in waiting:
        assert f"{SURFACE_CLIENT_WAIT_SEC[surface_id]} s" in SC.surface(surface_id).capabilities["approval"].evidence


def test_gateway_streaming_is_conditional_while_tool_stream_gate_is_off_by_default():
    default = Settings.model_fields["guard_gateway_tools_stream_enabled"].default
    streaming = SC.surface("gateway").capabilities["streaming"]
    assert default is False
    assert streaming.mode == C.CONDITIONAL
    assert "guard_gateway_tools_stream_enabled" in streaming.evidence
    assert any("Streamed text replies are never blocked" in g for g in SC.surface("gateway").known_gaps)


def test_gateway_declares_advisory_mode_ignored_while_no_gateway_code_reads_it():
    sources = [p.read_text() for p in GUARD_DIR.glob("gateway*.py")]
    assert not any("advisory_mode" in src for src in sources)
    assert SC.surface("gateway").capabilities["advisory_mode"].mode == C.IGNORED


def test_only_the_gateway_enforces_replies_before_return():
    enforced = {s.id for s in SC.SURFACES if s.capabilities["response"].mode == C.ENFORCED}
    assert enforced == {"gateway"}
    assert all(s.capabilities["streaming"].mode != C.ENFORCED for s in SC.SURFACES)


def test_mcp_guard_check_is_advisory_pre_call():
    assert SC.surface("mcp").capabilities["pre_call"].mode == C.ADVISORY


def test_no_surface_claims_live_acceptance_yet():
    # Flip a surface to verified only with evidence from a real install.
    assert {s.acceptance for s in SC.SURFACES} == {C.ACCEPTANCE_PENDING}


def _replace(surface_id: str, **changes):
    return tuple(dataclasses.replace(s, **changes) if s.id == surface_id else s for s in SC.SURFACES)


def test_validate_rejects_unknown_mode():
    decl = SC.surface("cursor")
    caps = {**decl.capabilities, "pre_call": SC.Capability("blocks", "x")}
    with pytest.raises(ValueError, match="pre_call"):
        SC.validate(_replace("cursor", capabilities=caps))


def test_validate_rejects_gates_the_pep_does_not_provide():
    with pytest.raises(ValueError, match="gates"):
        SC.validate(_replace("mcp", gates=frozenset({"response"})))


def test_validate_rejects_missing_evidence():
    decl = SC.surface("gateway")
    caps = {**decl.capabilities, "offline": SC.Capability(C.NOT_APPLICABLE, " ")}
    with pytest.raises(ValueError, match="evidence"):
        SC.validate(_replace("gateway", capabilities=caps))
