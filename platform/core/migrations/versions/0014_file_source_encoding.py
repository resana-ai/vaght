"""Text files keep the encoding they arrived in (``files.source_encoding``): Core accepts UTF-8,
UTF-16 with a byte-order mark and Windows-1256 text (Excel's CSV on Persian Windows), stores it as
UTF-8 and records what it was."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column(
        "files", sa.Column("source_encoding", sa.String(length=20), nullable=True), schema=S
    )


def downgrade() -> None:
    op.drop_column("files", "source_encoding", schema=S)
