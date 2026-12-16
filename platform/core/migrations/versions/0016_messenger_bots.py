"""Conversational bots: ``messenger_chats`` keeps each chat whose update a product took through a
connection (the chats the product may reply to), ``messenger_updates`` names the chat and the
callback query of each update, and ``messages.bot_params`` carries a bot reply's keyboard and the
message it answers."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.create_table(
        "messenger_chats",
        sa.Column("connection_id", sa.String(length=40), nullable=False),
        sa.Column("chat_id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("chat_type", sa.String(length=20), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            [f"{S}.connections.id"],
            name=op.f("fk_messenger_chats_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("connection_id", "chat_id", name=op.f("pk_messenger_chats")),
        schema=S,
    )
    op.add_column(
        "messenger_updates", sa.Column("chat_id", sa.String(length=40), nullable=True), schema=S
    )
    op.add_column(
        "messenger_updates",
        sa.Column("callback_query_id", sa.String(length=80), nullable=True),
        schema=S,
    )
    op.create_index(
        "ix_messenger_updates_callback",
        "messenger_updates",
        ["connection_id", "callback_query_id"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("callback_query_id IS NOT NULL"),
    )
    op.add_column(
        "messages",
        sa.Column("bot_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema=S,
    )


def downgrade() -> None:
    op.drop_column("messages", "bot_params", schema=S)
    op.drop_index(
        "ix_messenger_updates_callback",
        table_name="messenger_updates",
        schema=S,
        postgresql_where=sa.text("callback_query_id IS NOT NULL"),
    )
    op.drop_column("messenger_updates", "callback_query_id", schema=S)
    op.drop_column("messenger_updates", "chat_id", schema=S)
    op.drop_table("messenger_chats", schema=S)
