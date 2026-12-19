"""Shared entity reference schemas (E01-S04, #2681).

Thin, versioned shapes for the 14 cross-module entities. Each is a *reference*
(ids plus the few fields every consumer needs), not a new table: the mapping to
the owning ORM model is in docs/reference/shared-contracts.md. Where a canonical
type exists (``PolicyAction``) it is reused, not forked. Secrets and tool
inputs are never part of a contract shape.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.constants import ENTITY_SCHEMA_VERSION
from app.guard.policy_types import PolicyAction, PolicyDecision


class _Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class WorkspaceRef(_Entity):
    id: UUID
    name: str | None = None
    plan: str | None = None


class InstallationRef(_Entity):
    installation_id: str = Field(max_length=255)
    workspace_id: UUID
    device_id: str | None = None
    client_version: str | None = None


class IdentityRef(_Entity):
    type: Literal["user", "agent", "service", "system"]
    id: str = Field(max_length=255)
    workspace_id: UUID
    risk_tier: str | None = None


class ToolRef(_Entity):
    name: str = Field(max_length=255)
    ai_tool: str | None = None  # client surface, e.g. claude-code
    mcp_server_id: UUID | None = None


class McpServerRef(_Entity):
    id: UUID
    workspace_id: UUID
    name: str
    transport: str = "http"  # url/auth are deliberately excluded


class PermissionRef(_Entity):
    name: str = Field(pattern=r"^[a-z_]+(\.[a-z_]+)+$")


class PolicyRef(_Entity):
    rule_id: str = Field(max_length=100)
    source: str | None = None
    policy_hash: str | None = None


class ActionRef(_Entity):
    kind: str = Field(max_length=255)  # tool_call / event_type vocabulary
    surface: str | None = None


class Decision(_Entity):
    """Outcome of canonical policy evaluation or a bound approval."""

    action: PolicyAction | None = None  # canonical enum; None for legacy outcome strings
    outcome: str = Field(max_length=40)  # as stored: allowed / blocked / approval_pending ...
    workspace_id: UUID
    rule_id: str | None = None
    source: str | None = None
    reason: str | None = None
    defense_score: int = 0
    approval_id: UUID | None = None


class ApprovalRef(_Entity):
    """Subset of GET /guard/approvals items; tool_input and emails excluded."""

    id: UUID
    workspace_id: UUID
    rule_id: str
    tool_name: str | None = None
    surface: str
    status: str
    created_at: datetime
    timeout_at: datetime
    decided_at: datetime | None = None


class FindingRef(_Entity):
    id: str
    workspace_id: UUID
    kind: str
    severity: Literal["info", "low", "medium", "high", "critical"]
    source: str  # owning stream: policy, discovery, watchdog, ...


class AssessmentRef(_Entity):
    id: str
    workspace_id: UUID
    kind: str  # discovery_scan, certification, verify_run, online_score
    completed_at: datetime | None = None


class IncidentRef(_Entity):
    id: str
    workspace_id: UUID
    state: Literal["open", "acknowledged", "resolved"]
    finding_ids: list[str] = Field(default_factory=list)


class EvidenceRef(_Entity):
    id: str
    workspace_id: UUID
    kind: Literal["audit_event", "checkpoint", "export", "report"]
    entry_hash: str | None = None
    hash_version: int | None = None


class EntitlementRef(_Entity):
    workspace_id: UUID
    plan: str
    limits: dict[str, Any] = Field(default_factory=dict)


ENTITY_MODELS: dict[str, type[_Entity]] = {
    "Workspace": WorkspaceRef, "Installation": InstallationRef, "Identity": IdentityRef,
    "Tool": ToolRef, "McpServer": McpServerRef, "Permission": PermissionRef,
    "Policy": PolicyRef, "Action": ActionRef, "Decision": Decision,
    "Approval": ApprovalRef, "Finding": FindingRef, "Assessment": AssessmentRef,
    "Incident": IncidentRef, "Evidence": EvidenceRef, "Entitlement": EntitlementRef,
}

_OUTCOME = {PolicyAction.ALLOW: "allowed", PolicyAction.WARN: "warned",
            PolicyAction.APPROVAL: "approval_pending", PolicyAction.BLOCK: "blocked"}


def decision_from_policy(d: PolicyDecision, workspace_id: UUID) -> Decision:
    """Adapt the canonical evaluator output (no new evaluation logic)."""
    return Decision(
        action=d.action, outcome=_OUTCOME[d.action], workspace_id=workspace_id,
        rule_id=d.rule_id, source=d.source, reason=d.reason, defense_score=d.defense_score,
    )


def evidence_from_audit_row(row: Any) -> EvidenceRef:
    return EvidenceRef(
        id=str(row.id), workspace_id=row.workspace_id, kind="audit_event",
        entry_hash=row.entry_hash, hash_version=row.hash_version,
    )


__all__ = ["ENTITY_MODELS", "ENTITY_SCHEMA_VERSION", "decision_from_policy",
           "evidence_from_audit_row", *[m.__name__ for m in ENTITY_MODELS.values()]]
