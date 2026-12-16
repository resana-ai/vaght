"""Agent runs and approvals keep a SHA-256 of what their idempotency key names
(``idempotency_hash``), so a key reused for another run or approval is refused rather than
answered with the first one."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    for table in ("agent_runs", "approvals"):
        op.add_column(table, sa.Column("idempotency_hash", sa.String(length=64)), schema=S)


def downgrade() -> None:
    for table in ("approvals", "agent_runs"):
        op.drop_column(table, "idempotency_hash", schema=S)
