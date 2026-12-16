"""A grant may name the product's own reference for its subject (``hire:fori:<id>``,
``transfer:fori:<id>``) beside the verified contact, for people who have no Resana account."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.add_column("grants", sa.Column("subject_ref", sa.String(160), nullable=True), schema=S)


def downgrade() -> None:
    op.drop_column("grants", "subject_ref", schema=S)
