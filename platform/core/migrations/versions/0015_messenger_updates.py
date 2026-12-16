"""Bot updates for products (``messenger_updates``): what a connected Telegram or Bale bot
received, kept once per ``(connection_id, update_id)`` until the product that connected the bot
took it, with the webhook backoff for retries and ``dead`` for the ones it never took."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.create_table(
        "messenger_updates",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("connection_id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("update_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            [f"{S}.connections.id"],
            name=op.f("fk_messenger_updates_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messenger_updates")),
        sa.UniqueConstraint(
            "connection_id",
            "update_id",
            name=op.f("uq_messenger_updates_connection_id_update_id"),
        ),
        schema=S,
    )
    op.create_index(
        "ix_messenger_updates_due",
        "messenger_updates",
        ["next_attempt_at"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("status IN ('pending', 'retrying')"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_messenger_updates_due",
        table_name="messenger_updates",
        schema=S,
        postgresql_where=sa.text("status IN ('pending', 'retrying')"),
    )
    op.drop_table("messenger_updates", schema=S)
