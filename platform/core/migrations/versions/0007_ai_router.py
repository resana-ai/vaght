"""AI router: the persisted OpenRouter catalog and richer call logs.

``ai_models`` holds the catalog snapshot every replica routes on; ``ai_calls`` gains the operation
(chat, stream, embed, transcribe), route, run, cache flag and the models tried, and no longer needs a
prompt (raw chat and embeddings have none).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_models",
        sa.Column("id", sa.String(length=160), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("context_length", sa.Integer(), nullable=False),
        sa.Column("max_output", sa.Integer(), nullable=True),
        sa.Column(
            "input_modalities",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "output_modalities",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("prompt_price", sa.Float(), nullable=False),
        sa.Column("completion_price", sa.Float(), nullable=False),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("free", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_models")),
        schema="platform",
    )
    op.add_column(
        "ai_calls",
        sa.Column("operation", sa.String(length=20), server_default="chat", nullable=False),
        schema="platform",
    )
    op.add_column(
        "ai_calls", sa.Column("route", sa.String(length=40), nullable=True), schema="platform"
    )
    op.add_column(
        "ai_calls", sa.Column("run_id", sa.String(length=40), nullable=True), schema="platform"
    )
    op.add_column(
        "ai_calls",
        sa.Column("cached", sa.Boolean(), server_default="false", nullable=False),
        schema="platform",
    )
    op.add_column(
        "ai_calls",
        sa.Column(
            "attempts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        schema="platform",
    )
    op.alter_column(
        "ai_calls",
        "prompt_id",
        existing_type=sa.VARCHAR(length=120),
        nullable=True,
        schema="platform",
    )
    op.alter_column(
        "ai_calls", "prompt_version", existing_type=sa.INTEGER(), nullable=True, schema="platform"
    )
    op.create_index(
        op.f("ix_ai_calls_run_id"), "ai_calls", ["run_id"], unique=False, schema="platform"
    )


def downgrade() -> None:
    op.execute("DELETE FROM platform.ai_calls WHERE prompt_id IS NULL OR prompt_version IS NULL")
    op.drop_index(op.f("ix_ai_calls_run_id"), table_name="ai_calls", schema="platform")
    op.alter_column(
        "ai_calls", "prompt_version", existing_type=sa.INTEGER(), nullable=False, schema="platform"
    )
    op.alter_column(
        "ai_calls",
        "prompt_id",
        existing_type=sa.VARCHAR(length=120),
        nullable=False,
        schema="platform",
    )
    op.drop_column("ai_calls", "attempts", schema="platform")
    op.drop_column("ai_calls", "cached", schema="platform")
    op.drop_column("ai_calls", "run_id", schema="platform")
    op.drop_column("ai_calls", "route", schema="platform")
    op.drop_column("ai_calls", "operation", schema="platform")
    op.drop_table("ai_models", schema="platform")
