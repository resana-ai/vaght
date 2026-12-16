"""Files remember what they are for; labor-law packs record who reviewed them and when they
were released (and no longer carry an "illustrative" flag: only reviewed packs are published).

Existing packs, if any, keep their publisher as reviewer and their creation time as release time.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column("files", sa.Column("purpose", sa.String(80), nullable=True), schema=S)
    op.add_column(
        "labor_law_packs", sa.Column("reviewed_by", sa.String(160), nullable=True), schema=S
    )
    op.add_column(
        "labor_law_packs",
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        schema=S,
    )
    op.execute(
        f"UPDATE {S}.labor_law_packs SET reviewed_by = published_by, released_at = created_at"
    )
    op.alter_column("labor_law_packs", "reviewed_by", nullable=False, schema=S)
    op.alter_column("labor_law_packs", "released_at", nullable=False, schema=S)
    op.drop_column("labor_law_packs", "illustrative", schema=S)


def downgrade() -> None:
    op.add_column(
        "labor_law_packs",
        sa.Column("illustrative", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=S,
    )
    op.alter_column("labor_law_packs", "illustrative", server_default=None, schema=S)
    op.drop_column("labor_law_packs", "released_at", schema=S)
    op.drop_column("labor_law_packs", "reviewed_by", schema=S)
    op.drop_column("files", "purpose", schema=S)
