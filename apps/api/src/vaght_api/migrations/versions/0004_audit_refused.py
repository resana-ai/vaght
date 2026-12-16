"""An audit entry that Core refused for good keeps that mark, so the operator can see and count it.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("outbox", sa.Column("refused", sa.String(length=20), nullable=True))
    op.create_index(
        "ix_outbox_refused", "outbox", ["refused"], postgresql_where="refused IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_refused", table_name="outbox")
    op.drop_column("outbox", "refused")
