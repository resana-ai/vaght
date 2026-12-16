"""Union Platform API: sequences, suppressions, network, labour law, hand-offs, checkout items."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "platform"
JSONB_OBJECT = sa.text("'{}'::jsonb")
JSONB_LIST = sa.text("'[]'::jsonb")


def _jsonb(name: str, default: sa.TextClause) -> sa.Column[object]:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=default
    )


def _stamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    for column in (
        sa.Column("direction", sa.String(10), nullable=False, server_default="outbound"),
        sa.Column("kind", sa.String(40), nullable=True),
        sa.Column("ref", sa.String(120), nullable=True),
        sa.Column("from_address", sa.String(320), nullable=True),
        sa.Column("from_name", sa.String(200), nullable=True),
        _jsonb("headers", JSONB_OBJECT),
        _jsonb("buttons", JSONB_LIST),
        sa.Column("segments", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("sequence_id", sa.String(40), nullable=True),
        sa.Column("enrollment_id", sa.String(40), nullable=True),
        sa.Column("enrollment_ref", sa.String(120), nullable=True),
        sa.Column("step", sa.Integer(), nullable=True),
        sa.Column("reply_to_message_id", sa.String(40), nullable=True),
    ):
        op.add_column("messages", column, schema=S)
    for name in ("ref", "sequence_id", "enrollment_id", "reply_to_message_id"):
        op.create_index(f"ix_messages_{name}", "messages", [name], schema=S)

    op.alter_column("payments", "plan_id", existing_type=sa.String(40), nullable=True, schema=S)
    op.add_column("payments", sa.Column("item", sa.String(80), nullable=True), schema=S)
    op.add_column("payments", sa.Column("return_url", sa.Text(), nullable=True), schema=S)
    op.add_column(
        "market_applications",
        sa.Column("source", sa.String(40), nullable=False, server_default="marketplace"),
        schema=S,
    )

    op.create_table(
        "sequences",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("org_id", sa.String(40), nullable=False),
        sa.Column("product", sa.String(40), nullable=False),
        sa.Column("ref", sa.String(120), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        _jsonb("sender", JSONB_OBJECT),
        _jsonb("steps", JSONB_LIST),
        _jsonb("send_window", JSONB_OBJECT),
        sa.Column("stop_on_reply", sa.Boolean(), nullable=False),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["org_id"],
            [f"{S}.orgs.id"],
            name=op.f("fk_sequences_org_id_orgs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sequences")),
        schema=S,
    )
    op.create_index("ix_sequences_org_id", "sequences", ["org_id"], schema=S)

    op.create_table(
        "enrollments",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("sequence_id", sa.String(40), nullable=False),
        sa.Column("org_id", sa.String(40), nullable=False),
        sa.Column("ref", sa.String(120), nullable=False),
        sa.Column("recipient_sealed", sa.Text(), nullable=False),
        _jsonb("contact_hashes", JSONB_OBJECT),
        sa.Column("variables_sealed", sa.Text(), nullable=True),
        sa.Column("channels", postgresql.ARRAY(sa.String(20)), nullable=True),
        sa.Column("next_step", sa.Integer(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("stopped_reason", sa.String(80), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["sequence_id"],
            [f"{S}.sequences.id"],
            name=op.f("fk_enrollments_sequence_id_sequences"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_enrollments")),
        schema=S,
    )
    op.create_index("ix_enrollments_sequence_id", "enrollments", ["sequence_id"], schema=S)
    op.create_index("ix_enrollments_org_id", "enrollments", ["org_id"], schema=S)
    op.create_index("ix_enrollments_ref", "enrollments", ["ref"], schema=S)
    op.create_index("ix_enrollments_status_due_at", "enrollments", ["status", "due_at"], schema=S)

    op.create_table(
        "suppressions",
        sa.Column("org_id", sa.String(40), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("contact_hash", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(80), nullable=False),
        sa.Column("product", sa.String(40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("org_id", "channel", "contact_hash", name=op.f("pk_suppressions")),
        schema=S,
    )

    op.create_table(
        "labor_law_packs",
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        _jsonb("values", JSONB_OBJECT),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("illustrative", sa.Boolean(), nullable=False),
        sa.Column("published_by", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("year", "revision", name=op.f("pk_labor_law_packs")),
        schema=S,
    )

    op.create_table(
        "network_profiles",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("user_id", sa.String(40), nullable=False),
        sa.Column("headline", sa.String(200), nullable=True),
        sa.Column("city", sa.String(120), nullable=True),
        sa.Column("remote_ok", sa.Boolean(), nullable=False),
        sa.Column("experience_years", sa.Integer(), nullable=True),
        sa.Column("skills", postgresql.ARRAY(sa.String(80)), nullable=False),
        sa.Column("industries", postgresql.ARRAY(sa.String(80)), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("visible_fields", postgresql.ARRAY(sa.String(40)), nullable=False),
        sa.Column("discoverable", sa.Boolean(), nullable=False),
        sa.Column("embedding", postgresql.ARRAY(sa.Float()), nullable=True),
        sa.Column("visibility_version", sa.Integer(), nullable=False),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["user_id"],
            [f"{S}.users.id"],
            name=op.f("fk_network_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_network_profiles")),
        schema=S,
    )
    op.create_index(
        "ix_network_profiles_user_id", "network_profiles", ["user_id"], unique=True, schema=S
    )

    op.create_table(
        "contact_requests",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("org_id", sa.String(40), nullable=False),
        sa.Column("product", sa.String(40), nullable=False),
        sa.Column("profile_id", sa.String(40), nullable=False),
        sa.Column("message_id", sa.String(40), nullable=False),
        sa.Column("ref", sa.String(120), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"],
            [f"{S}.orgs.id"],
            name=op.f("fk_contact_requests_org_id_orgs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            [f"{S}.network_profiles.id"],
            name=op.f("fk_contact_requests_profile_id_network_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contact_requests")),
        schema=S,
    )
    op.create_index("ix_contact_requests_org_id", "contact_requests", ["org_id"], schema=S)
    op.create_index("ix_contact_requests_profile_id", "contact_requests", ["profile_id"], schema=S)

    op.create_table(
        "contact_grants",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("org_id", sa.String(40), nullable=False),
        sa.Column("profile_id", sa.String(40), nullable=False),
        sa.Column("request_id", sa.String(40), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            [f"{S}.network_profiles.id"],
            name=op.f("fk_contact_grants_profile_id_network_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contact_grants")),
        sa.UniqueConstraint(
            "org_id", "profile_id", name=op.f("uq_contact_grants_org_id_profile_id")
        ),
        schema=S,
    )
    op.create_index("ix_contact_grants_org_id", "contact_grants", ["org_id"], schema=S)
    op.create_index("ix_contact_grants_profile_id", "contact_grants", ["profile_id"], schema=S)

    op.create_table(
        "hire_records",
        sa.Column("product", sa.String(40), nullable=False),
        sa.Column("ref_id", sa.String(80), nullable=False),
        sa.Column("org_id", sa.String(40), nullable=False),
        sa.Column("user_id", sa.String(40), nullable=True),
        sa.Column("data_sealed", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"],
            [f"{S}.orgs.id"],
            name=op.f("fk_hire_records_org_id_orgs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("product", "ref_id", name=op.f("pk_hire_records")),
        schema=S,
    )
    op.create_index("ix_hire_records_org_id", "hire_records", ["org_id"], schema=S)
    op.create_index("ix_hire_records_user_id", "hire_records", ["user_id"], schema=S)

    op.create_table(
        "handoffs",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("from_product", sa.String(40), nullable=False),
        sa.Column("to_product", sa.String(40), nullable=False),
        sa.Column("user_id", sa.String(40), nullable=False),
        sa.Column("file_id", sa.String(40), nullable=False),
        sa.Column("purpose", sa.String(60), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_handoffs")),
        schema=S,
    )
    op.create_index("ix_handoffs_user_id", "handoffs", ["user_id"], schema=S)


def downgrade() -> None:
    for table in (
        "handoffs",
        "hire_records",
        "contact_grants",
        "contact_requests",
        "network_profiles",
        "labor_law_packs",
        "suppressions",
        "enrollments",
        "sequences",
    ):
        op.drop_table(table, schema=S)
    op.drop_column("market_applications", "source", schema=S)
    op.drop_column("payments", "return_url", schema=S)
    op.drop_column("payments", "item", schema=S)
    op.alter_column("payments", "plan_id", existing_type=sa.String(40), nullable=False, schema=S)
    for name in ("ref", "sequence_id", "enrollment_id", "reply_to_message_id"):
        op.drop_index(f"ix_messages_{name}", "messages", schema=S)
    for name in (
        "reply_to_message_id",
        "step",
        "enrollment_ref",
        "enrollment_id",
        "sequence_id",
        "segments",
        "buttons",
        "headers",
        "from_name",
        "from_address",
        "ref",
        "kind",
        "direction",
    ):
        op.drop_column("messages", name, schema=S)
