"""Idempotency-Key records the request they answered: a hash of the canonical request (method, path
and query, org, caller, body), so reusing a key for another request is refused, and a state, so a
retry while the first request is still running is told so."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column("idempotency", sa.Column("request_hash", sa.String(length=64)), schema=S)
    op.add_column(
        "idempotency",
        sa.Column("state", sa.String(length=10), server_default="done", nullable=False),
        schema=S,
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM {S}.idempotency WHERE state <> 'done'")
    op.drop_column("idempotency", "state", schema=S)
    op.drop_column("idempotency", "request_hash", schema=S)
