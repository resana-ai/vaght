"""Agent runtime: durable runs and their steps and tool calls, approvals, the action ledger,
memory, autonomy profiles, one-shot policy grants and sandboxes.

Runs executed by Core are claimed with ``FOR UPDATE SKIP LOCKED`` through the partial index
``ix_agent_runs_runnable``; product-executed runs (Ahanroba, Niroo) are only registered here.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_ledger",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("run_id", sa.String(length=80), nullable=True),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=True),
        sa.Column("action", sa.String(length=160), nullable=False),
        sa.Column("tool_class", sa.String(length=20), nullable=True),
        sa.Column("on_behalf_of", sa.String(length=80), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "input",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "output",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("approval_id", sa.String(length=40), nullable=True),
        sa.Column(
            "cost",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "entry",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_ledger")),
        schema="platform",
    )
    op.create_index(
        "ix_agent_ledger_org_at", "agent_ledger", ["org_id", "at"], unique=False, schema="platform"
    )
    op.create_index(
        op.f("ix_agent_ledger_run_id"), "agent_ledger", ["run_id"], unique=False, schema="platform"
    )
    op.create_table(
        "agent_memory",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.String(length=40), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_memory")),
        sa.UniqueConstraint(
            "org_id",
            "user_id",
            "agent",
            "key",
            name=op.f("uq_agent_memory_org_id_user_id_agent_key"),
        ),
        schema="platform",
    )
    op.create_index(
        op.f("ix_agent_memory_org_id"), "agent_memory", ["org_id"], unique=False, schema="platform"
    )
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=60), nullable=False),
        sa.Column("executor", sa.String(length=20), nullable=False),
        sa.Column("subject_ref", sa.String(length=200), nullable=True),
        sa.Column("requested_by", sa.String(length=80), nullable=True),
        sa.Column("on_behalf_of", sa.String(length=40), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("autonomy", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column(
            "input",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "output",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column(
            "budget",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "usage",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "scopes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("step_seq", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(length=80), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("trace_id", sa.String(length=32), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_runs")),
        sa.UniqueConstraint(
            "org_id",
            "product",
            "idempotency_key",
            name=op.f("uq_agent_runs_org_id_product_idempotency_key"),
        ),
        schema="platform",
    )
    op.create_index(
        "ix_agent_runs_org_created",
        "agent_runs",
        ["org_id", "created_at"],
        unique=False,
        schema="platform",
    )
    op.create_index(
        "ix_agent_runs_runnable",
        "agent_runs",
        ["status", "lease_until"],
        unique=False,
        schema="platform",
        postgresql_where=sa.text("status IN ('queued', 'running') AND executor = 'core'"),
    )
    op.create_table(
        "agent_steps",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=40), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("consumed", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_steps")),
        sa.UniqueConstraint("run_id", "seq", name=op.f("uq_agent_steps_run_id_seq")),
        schema="platform",
    )
    op.create_index(
        op.f("ix_agent_steps_run_id"), "agent_steps", ["run_id"], unique=False, schema="platform"
    )
    op.create_table(
        "agent_tool_calls",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("run_id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("step_seq", sa.Integer(), nullable=False),
        sa.Column("call_id", sa.String(length=120), nullable=False),
        sa.Column("tool", sa.String(length=160), nullable=False),
        sa.Column("tool_class", sa.String(length=20), nullable=False),
        sa.Column(
            "arguments",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("approval_id", sa.String(length=40), nullable=True),
        sa.Column("idempotency_key", sa.String(length=120), nullable=False),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tool_calls")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_agent_tool_calls_idempotency_key")),
        schema="platform",
    )
    op.create_index(
        op.f("ix_agent_tool_calls_run_id"),
        "agent_tool_calls",
        ["run_id"],
        unique=False,
        schema="platform",
    )
    op.create_table(
        "approvals",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=True),
        sa.Column("kind", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=160), nullable=True),
        sa.Column("action_class", sa.String(length=20), nullable=False),
        sa.Column("tool", sa.String(length=200), nullable=True),
        sa.Column("subject_ref", sa.String(length=200), nullable=True),
        sa.Column("on_behalf_of", sa.String(length=80), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "summary_i18n",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "editable",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("edited_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "approver_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("approver_role", sa.String(length=40), nullable=True),
        sa.Column("review_url", sa.Text(), nullable=True),
        sa.Column("callback_ref", sa.String(length=300), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("requested_by", sa.String(length=80), nullable=True),
        sa.Column("requester_user_id", sa.String(length=40), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("decided_by", sa.String(length=80), nullable=True),
        sa.Column("decided_via", sa.String(length=40), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column("tool_call_id", sa.String(length=40), nullable=True),
        sa.Column("outcome", sa.String(length=20), nullable=True),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approvals")),
        sa.UniqueConstraint(
            "org_id",
            "product",
            "idempotency_key",
            name=op.f("uq_approvals_org_id_product_idempotency_key"),
        ),
        schema="platform",
    )
    op.create_index(
        "ix_approvals_org_status",
        "approvals",
        ["org_id", "status", "created_at"],
        unique=False,
        schema="platform",
    )
    op.create_index(
        op.f("ix_approvals_run_id"), "approvals", ["run_id"], unique=False, schema="platform"
    )
    op.create_table(
        "autonomy_profiles",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.String(length=40), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=False),
        sa.Column("mode", sa.String(length=40), nullable=False),
        sa.Column(
            "caps",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.String(length=80), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autonomy_profiles")),
        sa.UniqueConstraint(
            "org_id", "user_id", "agent", name=op.f("uq_autonomy_profiles_org_id_user_id_agent")
        ),
        schema="platform",
    )
    op.create_table(
        "policy_grants",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("subject", sa.String(length=80), nullable=False),
        sa.Column("agent", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=160), nullable=False),
        sa.Column("approval_id", sa.String(length=40), nullable=True),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column("remaining", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policy_grants")),
        schema="platform",
    )
    op.create_index(
        "ix_policy_grants_lookup",
        "policy_grants",
        ["org_id", "subject", "agent", "action"],
        unique=False,
        schema="platform",
    )
    op.create_table(
        "sandboxes",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("provider_ref", sa.String(length=200), nullable=True),
        sa.Column("image", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column(
            "limits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("exec_count", sa.Integer(), nullable=False),
        sa.Column("seconds_used", sa.Double(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandboxes")),
        schema="platform",
    )
    op.create_index(
        "ix_sandboxes_live", "sandboxes", ["status", "expires_at"], unique=False, schema="platform"
    )
    op.create_index(
        op.f("ix_sandboxes_org_id"), "sandboxes", ["org_id"], unique=False, schema="platform"
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_sandboxes_org_id"), table_name="sandboxes", schema="platform")
    op.drop_index("ix_sandboxes_live", table_name="sandboxes", schema="platform")
    op.drop_table("sandboxes", schema="platform")
    op.drop_index("ix_policy_grants_lookup", table_name="policy_grants", schema="platform")
    op.drop_table("policy_grants", schema="platform")
    op.drop_table("autonomy_profiles", schema="platform")
    op.drop_index(op.f("ix_approvals_run_id"), table_name="approvals", schema="platform")
    op.drop_index("ix_approvals_org_status", table_name="approvals", schema="platform")
    op.drop_table("approvals", schema="platform")
    op.drop_index(
        op.f("ix_agent_tool_calls_run_id"), table_name="agent_tool_calls", schema="platform"
    )
    op.drop_table("agent_tool_calls", schema="platform")
    op.drop_index(op.f("ix_agent_steps_run_id"), table_name="agent_steps", schema="platform")
    op.drop_table("agent_steps", schema="platform")
    op.drop_index(
        "ix_agent_runs_runnable",
        table_name="agent_runs",
        schema="platform",
        postgresql_where=sa.text("status IN ('queued', 'running') AND executor = 'core'"),
    )
    op.drop_index("ix_agent_runs_org_created", table_name="agent_runs", schema="platform")
    op.drop_table("agent_runs", schema="platform")
    op.drop_index(op.f("ix_agent_memory_org_id"), table_name="agent_memory", schema="platform")
    op.drop_table("agent_memory", schema="platform")
    op.drop_index(op.f("ix_agent_ledger_run_id"), table_name="agent_ledger", schema="platform")
    op.drop_index("ix_agent_ledger_org_at", table_name="agent_ledger", schema="platform")
    op.drop_table("agent_ledger", schema="platform")
