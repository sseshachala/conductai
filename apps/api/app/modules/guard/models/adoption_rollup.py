"""Daily rollup of guard events for the adoption metrics (#2682). Derived data: rebuildable from events."""
import sqlalchemy as sa
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String, Text
from sqlalchemy.dialects.postgresql import UUID

from app.core.database import Base


def _count(name: str) -> Column:
    return Column(name, Integer, nullable=False, server_default=sa.text("0"))


class GuardAdoptionDaily(Base):
    """One row per (workspace, UTC day, actor, surface, source). Counts are non-synthetic unless noted."""
    __tablename__ = "guard_adoption_daily"

    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE",
                          name="fk_guard_adoption_daily_workspace_id"), nullable=False)
    day = Column(Date, nullable=False)
    actor = Column(Text, nullable=False)             # COALESCE(agent_identity_id, clerk_user_id); '' = unattributed
    ai_tool = Column(String(50), nullable=False)
    source = Column(String(20), nullable=False)
    live_events = _count("live_events")              # non-synthetic enforced decisions
    synthetic_events = _count("synthetic_events")
    error_events = _count("error_events")
    override_events = _count("override_events")      # approved
    gated_events = _count("gated_events")            # blocked, approved, rejected
    timeout_events = _count("timeout_events")
    unavailable_blocks = _count("unavailable_blocks")
    lifecycle_rows = _count("lifecycle_rows")
    lifecycle_failed = _count("lifecycle_failed")
    first_enforced_at = Column(DateTime(timezone=True), nullable=True)
    first_block_at = Column(DateTime(timezone=True), nullable=True)
    first_verified_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (PrimaryKeyConstraint("workspace_id", "day", "actor", "ai_tool", "source",
                                           name="pk_guard_adoption_daily"),)


class GuardAdoptionUserDaily(Base):
    """Funnel facts per member per UTC day."""
    __tablename__ = "guard_adoption_user_daily"

    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE",
                          name="fk_guard_adoption_user_daily_workspace_id"), nullable=False)
    day = Column(Date, nullable=False)
    clerk_user_id = Column(Text, nullable=False)
    installed = Column(Boolean, nullable=False, server_default=sa.text("false"))
    protected = Column(Boolean, nullable=False, server_default=sa.text("false"))
    __table_args__ = (PrimaryKeyConstraint("workspace_id", "day", "clerk_user_id",
                                           name="pk_guard_adoption_user_daily"),)


class GuardAdoptionRollupState(Base):
    """Backfill cursor per workspace: days up to ``backfilled_through`` are finalised."""
    __tablename__ = "guard_adoption_rollup_state"

    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE",
                          name="fk_guard_adoption_rollup_state_workspace_id"), nullable=False)
    backfilled_through = Column(Date, nullable=True)
    refinalized_on = Column(Date, nullable=True)     # last UTC date the nightly re-derivation ran
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))
    __table_args__ = (PrimaryKeyConstraint("workspace_id", name="pk_guard_adoption_rollup_state"),)
