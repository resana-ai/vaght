"""Installed products: a product's service token acts in an org only while the product is
installed there (``org_products``). Installs come from creating the org through one of the
product's clients, an owner or admin (``PUT /platform/v1/orgs/{org_id}/products/{product}``), a
checkout or a staff plan change. Each org keeps the products it had an active subscription to."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"


def upgrade() -> None:
    op.create_table(
        "org_products",
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("product", sa.String(length=40), nullable=False),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("installed_by", sa.String(length=80), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"],
            [f"{S}.orgs.id"],
            name=op.f("fk_org_products_org_id_orgs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product"],
            [f"{S}.products.id"],
            name=op.f("fk_org_products_product_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("org_id", "product", name=op.f("pk_org_products")),
        schema=S,
    )
    op.create_index(
        op.f("ix_org_products_product"), "org_products", ["product"], unique=False, schema=S
    )
    op.execute(
        f"""
        INSERT INTO {S}.org_products (org_id, product, installed_at, source)
        SELECT s.org_id, s.product, s.created_at, 'subscription'
        FROM {S}.subscriptions s
        JOIN {S}.products p ON p.id = s.product
        JOIN {S}.orgs o ON o.id = s.org_id
        WHERE s.status = 'active'
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_org_products_product"), table_name="org_products", schema=S)
    op.drop_table("org_products", schema=S)
