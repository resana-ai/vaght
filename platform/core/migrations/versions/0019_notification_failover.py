"""Notification failover: a message knows the notification it carries (``notification_id``), who it
is for as a reference (``recipient_ref``, never a phone or e-mail), its place in a failover chain
(``failover_rank``) and why it failed (``failure_reason``), so ``core.message.failed`` can name
them and Core can try the next channel when one fails.

``idempotency_hash`` is what a message key (``idempotency_key``) names, so a key reused for
another message is refused rather than answered with the first."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column("messages", sa.Column("notification_id", sa.String(length=40)), schema=S)
    op.add_column("messages", sa.Column("recipient_ref", sa.String(length=120)), schema=S)
    op.add_column("messages", sa.Column("failover_rank", sa.Integer()), schema=S)
    op.add_column("messages", sa.Column("failure_reason", sa.String(length=40)), schema=S)
    op.add_column("messages", sa.Column("idempotency_hash", sa.String(length=64)), schema=S)
    op.create_index(
        op.f("ix_messages_notification_id"),
        "messages",
        ["notification_id"],
        unique=False,
        schema=S,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_messages_notification_id"), table_name="messages", schema=S)
    op.execute(
        f"UPDATE {S}.messages SET status = 'suppressed', error = 'failover removed', "
        "next_attempt_at = NULL WHERE status = 'standby'"
    )
    op.drop_column("messages", "idempotency_hash", schema=S)
    op.drop_column("messages", "failure_reason", schema=S)
    op.drop_column("messages", "failover_rank", schema=S)
    op.drop_column("messages", "recipient_ref", schema=S)
    op.drop_column("messages", "notification_id", schema=S)
