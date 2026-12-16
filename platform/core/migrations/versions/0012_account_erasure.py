"""Account erasure: a deletion request waits out a grace window (``erase_after``) the person can
cancel, then the scheduler erases the account and marks the user row ``erased_at``."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column("users", sa.Column("erased_at", sa.DateTime(timezone=True)), schema=S)
    op.add_column("dsr_requests", sa.Column("erase_after", sa.DateTime(timezone=True)), schema=S)
    op.add_column("dsr_requests", sa.Column("cancelled_at", sa.DateTime(timezone=True)), schema=S)
    op.create_index(
        "ix_dsr_requests_due",
        "dsr_requests",
        ["erase_after"],
        schema=S,
        postgresql_where=sa.text("status = 'scheduled'"),
    )


def downgrade() -> None:
    op.drop_index("ix_dsr_requests_due", table_name="dsr_requests", schema=S)
    op.drop_column("dsr_requests", "cancelled_at", schema=S)
    op.drop_column("dsr_requests", "erase_after", schema=S)
    op.drop_column("users", "erased_at", schema=S)
