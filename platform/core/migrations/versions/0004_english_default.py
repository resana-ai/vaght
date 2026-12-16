from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("users", "locale", server_default="en", schema="platform")


def downgrade() -> None:
    op.alter_column("users", "locale", server_default="fa", schema="platform")
