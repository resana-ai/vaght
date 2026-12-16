"""Bot hook pings: ``messenger_updates`` also carries test deliveries (``kind: ping``) that an
owner or admin, or the product itself, asks for. A ping belongs to no connection and no update."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column(
        "messenger_updates",
        sa.Column("kind", sa.String(length=10), server_default="update", nullable=False),
        schema=S,
    )
    op.alter_column("messenger_updates", "connection_id", nullable=True, schema=S)
    op.alter_column("messenger_updates", "update_id", nullable=True, schema=S)
    op.create_check_constraint(
        op.f("ck_messenger_updates_update_has_source"),
        "messenger_updates",
        "kind = 'ping' OR (connection_id IS NOT NULL AND update_id IS NOT NULL)",
        schema=S,
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_messenger_updates_update_has_source"), "messenger_updates", schema=S
    )
    op.execute(f"DELETE FROM {S}.messenger_updates WHERE kind = 'ping'")
    op.alter_column("messenger_updates", "update_id", nullable=False, schema=S)
    op.alter_column("messenger_updates", "connection_id", nullable=False, schema=S)
    op.drop_column("messenger_updates", "kind", schema=S)
