"""Product manifests: launcher, MCP and event routing data, OAuth client grants and audiences."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB_OBJECT = sa.text("'{}'::jsonb")
JSONB_LIST = sa.text("'[]'::jsonb")


def _jsonb(name: str, default: sa.TextClause) -> sa.Column[object]:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=default
    )


def upgrade() -> None:
    for column in (
        _jsonb("summary", JSONB_OBJECT),
        sa.Column("api_url", sa.Text(), nullable=True),
        _jsonb("mcp", JSONB_OBJECT),
        _jsonb("events", JSONB_OBJECT),
        _jsonb("tools", JSONB_OBJECT),
        _jsonb("agents", JSONB_LIST),
        _jsonb("manifest", JSONB_OBJECT),
        sa.Column("manifest_digest", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=10), nullable=False, server_default="api"),
    ):
        op.add_column("products", column, schema="platform")
    for name in ("allowed_scopes", "grant_types", "audiences"):
        op.add_column(
            "oauth_clients",
            sa.Column(name, postgresql.ARRAY(sa.Text()), nullable=False, server_default="{}"),
            schema="platform",
        )
    op.add_column(
        "oauth_clients",
        sa.Column("actor", sa.String(length=10), nullable=False, server_default="service"),
        schema="platform",
    )


def downgrade() -> None:
    for name in ("actor", "audiences", "grant_types", "allowed_scopes"):
        op.drop_column("oauth_clients", name, schema="platform")
    for name in (
        "source",
        "manifest_digest",
        "manifest",
        "agents",
        "tools",
        "events",
        "mcp",
        "api_url",
        "summary",
    ):
        op.drop_column("products", name, schema="platform")
