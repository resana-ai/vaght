from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from resana_core.db import Base, jsonb_dict, jsonb_list

RUN_STATES = (
    "queued",
    "running",
    "awaiting_approval",
    "succeeded",
    "failed",
    "cancelled",
    "budget_exhausted",
)
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "budget_exhausted"})


class AgentRun(Base):
    """A durable agent run. Core-executed runs follow the state machine in RUN_STATES; product-owned
    agents (``executor = 'product'``) register their runs here and report status themselves."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        Index(
            "ix_agent_runs_runnable",
            "status",
            "lease_until",
            postgresql_where=text("status IN ('queued', 'running') AND executor = 'core'"),
        ),
        Index("ix_agent_runs_org_created", "org_id", "created_at"),
        UniqueConstraint("org_id", "product", "idempotency_key"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40))
    product: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(60), default="agent")
    executor: Mapped[str] = mapped_column(String(20), default="core")
    subject_ref: Mapped[str | None] = mapped_column(String(200))
    requested_by: Mapped[str | None] = mapped_column(String(80))
    on_behalf_of: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    autonomy: Mapped[str] = mapped_column(String(40), default="act_with_approval")
    title: Mapped[str | None] = mapped_column(String(200))
    input: Mapped[dict[str, Any]] = jsonb_dict()
    output: Mapped[dict[str, Any]] = jsonb_dict()
    error: Mapped[str | None] = mapped_column(Text)
    status_reason: Mapped[str | None] = mapped_column(Text)
    budget: Mapped[dict[str, Any]] = jsonb_dict()
    usage: Mapped[dict[str, Any]] = jsonb_dict()
    scopes: Mapped[list[str]] = jsonb_list()
    step_seq: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    trace_id: Mapped[str | None] = mapped_column(String(32))
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    # SHA-256 of the request the key names (resana_core.idempotency): reused for another, refused
    idempotency_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentStep(Base):
    """What happened in a run, in order: the SSE stream and the UI read these. Steps keep the
    real values, so only people who may see the run read them; text is masked on its way to an
    external model and in the ledger, not here."""

    __tablename__ = "agent_steps"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30))
    payload: Mapped[dict[str, Any]] = jsonb_dict()
    consumed: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AgentToolCall(Base):
    __tablename__ = "agent_tool_calls"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    org_id: Mapped[str] = mapped_column(String(40))
    step_seq: Mapped[int] = mapped_column(Integer)
    call_id: Mapped[str] = mapped_column(String(120))
    tool: Mapped[str] = mapped_column(String(160))
    tool_class: Mapped[str] = mapped_column(String(20))
    arguments: Mapped[dict[str, Any]] = jsonb_dict()
    status: Mapped[str] = mapped_column(String(30))
    decision: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(Text)
    approval_id: Mapped[str | None] = mapped_column(String(40))
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True)
    result: Mapped[dict[str, Any]] = jsonb_dict()
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Approval(Base):
    """A human decision an agent asked for. ``payload`` is what the agent proposed; the decider may
    change the ``editable`` fields and ``edited_payload`` is what was approved. Products learn the
    decision from ``core.approval.decided`` and read payload and note with ``GET /approvals/{id}``
    (events carry no personal data)."""

    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approvals_org_status", "org_id", "status", "created_at"),
        UniqueConstraint("org_id", "product", "idempotency_key"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40))
    product: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str | None] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(80), default="generic")
    action: Mapped[str | None] = mapped_column(String(160))
    action_class: Mapped[str] = mapped_column(String(20), default="outward")
    tool: Mapped[str | None] = mapped_column(String(200))
    subject_ref: Mapped[str | None] = mapped_column(String(200))
    on_behalf_of: Mapped[str | None] = mapped_column(String(80))
    title: Mapped[str | None] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)
    summary_i18n: Mapped[dict[str, str]] = jsonb_dict()
    payload: Mapped[dict[str, Any]] = jsonb_dict()
    editable: Mapped[list[str]] = jsonb_list()
    edited_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    approver_ids: Mapped[list[str]] = jsonb_list()
    approver_role: Mapped[str | None] = mapped_column(String(40))
    review_url: Mapped[str | None] = mapped_column(Text)
    callback_ref: Mapped[str | None] = mapped_column(String(300))
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    # SHA-256 of the request the key names (resana_core.idempotency): reused for another, refused
    idempotency_hash: Mapped[str | None] = mapped_column(String(64))
    requested_by: Mapped[str | None] = mapped_column(String(80))
    # a person named here may not decide (segregation of duties); agents' own users may
    requester_user_id: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30), default="pending")
    decided_by: Mapped[str | None] = mapped_column(String(80))
    decided_via: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[str | None] = mapped_column(String(40), index=True)
    tool_call_id: Mapped[str | None] = mapped_column(String(40))
    outcome: Mapped[str | None] = mapped_column(String(20))
    result: Mapped[dict[str, Any]] = jsonb_dict()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LedgerEntry(Base):
    __tablename__ = "agent_ledger"
    __table_args__ = (Index("ix_agent_ledger_org_at", "org_id", "at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40))
    run_id: Mapped[str | None] = mapped_column(String(80), index=True)
    product: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str | None] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(160))
    tool_class: Mapped[str | None] = mapped_column(String(20))
    on_behalf_of: Mapped[str | None] = mapped_column(String(80))
    reason: Mapped[str | None] = mapped_column(Text)
    input: Mapped[dict[str, Any]] = jsonb_dict()
    output: Mapped[dict[str, Any]] = jsonb_dict()
    approval_id: Mapped[str | None] = mapped_column(String(40))
    cost: Mapped[dict[str, Any]] = jsonb_dict()
    entry: Mapped[dict[str, Any]] = jsonb_dict()
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MemoryItem(Base):
    """What an agent remembers. Visible to and deletable by the people it is about."""

    __tablename__ = "agent_memory"
    __table_args__ = (UniqueConstraint("org_id", "user_id", "agent", "key"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    user_id: Mapped[str] = mapped_column(String(40), default="")
    agent: Mapped[str] = mapped_column(String(80))
    key: Mapped[str] = mapped_column(String(200))
    value: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AutonomyProfile(Base):
    """Autonomy of an agent for an org (``user_id = ''``) or for one person in it."""

    __tablename__ = "autonomy_profiles"
    __table_args__ = (UniqueConstraint("org_id", "user_id", "agent"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40))
    user_id: Mapped[str] = mapped_column(String(40), default="")
    agent: Mapped[str] = mapped_column(String(80), default="*")
    mode: Mapped[str] = mapped_column(String(40))
    caps: Mapped[dict[str, Any]] = jsonb_dict()
    updated_by: Mapped[str] = mapped_column(String(80))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PolicyGrant(Base):
    """A one-shot permission Core hands to a product for an action Core already cleared."""

    __tablename__ = "policy_grants"
    __table_args__ = (Index("ix_policy_grants_lookup", "org_id", "subject", "agent", "action"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40))
    subject: Mapped[str] = mapped_column(String(80))
    agent: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(160))
    approval_id: Mapped[str | None] = mapped_column(String(40))
    run_id: Mapped[str | None] = mapped_column(String(40))
    remaining: Mapped[int] = mapped_column(Integer, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Sandbox(Base):
    __tablename__ = "sandboxes"
    __table_args__ = (Index("ix_sandboxes_live", "status", "expires_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(40), index=True)
    product: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(20))
    provider_ref: Mapped[str | None] = mapped_column(String(200))
    image: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(80))
    run_id: Mapped[str | None] = mapped_column(String(40))
    limits: Mapped[dict[str, Any]] = jsonb_dict()
    exec_count: Mapped[int] = mapped_column(Integer, default=0)
    seconds_used: Mapped[float] = mapped_column(default=0.0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
