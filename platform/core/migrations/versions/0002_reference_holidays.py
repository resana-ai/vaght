from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULES: tuple[tuple[str, int, int, str, str], ...] = (
    ("jalali", 1, 1, "نوروز", "Nowruz"),
    ("jalali", 1, 2, "نوروز", "Nowruz"),
    ("jalali", 1, 3, "نوروز", "Nowruz"),
    ("jalali", 1, 4, "نوروز", "Nowruz"),
    ("jalali", 1, 12, "روز جمهوری اسلامی", "Islamic Republic Day"),
    ("jalali", 1, 13, "روز طبیعت", "Nature Day"),
    ("jalali", 3, 14, "رحلت امام خمینی", "Demise of Imam Khomeini"),
    ("jalali", 3, 15, "قیام ۱۵ خرداد", "Khordad 15 Uprising"),
    ("jalali", 11, 22, "پیروزی انقلاب اسلامی", "Islamic Revolution Victory Day"),
    ("jalali", 12, 29, "ملی شدن صنعت نفت", "Oil Nationalization Day"),
    ("hijri", 1, 9, "تاسوعا", "Tasua"),
    ("hijri", 1, 10, "عاشورا", "Ashura"),
    ("hijri", 2, 20, "اربعین", "Arbaeen"),
    (
        "hijri",
        2,
        28,
        "رحلت پیامبر و شهادت امام حسن مجتبی",
        "Demise of the Prophet and Martyrdom of Imam Hassan",
    ),
    ("hijri", 2, 30, "شهادت امام رضا", "Martyrdom of Imam Reza"),
    ("hijri", 3, 8, "شهادت امام حسن عسکری", "Martyrdom of Imam Hassan Askari"),
    ("hijri", 3, 17, "میلاد پیامبر و امام جعفر صادق", "Birth of the Prophet and Imam Sadegh"),
    ("hijri", 6, 3, "شهادت حضرت فاطمه", "Martyrdom of Fatima"),
    ("hijri", 7, 13, "ولادت امام علی", "Birth of Imam Ali"),
    ("hijri", 7, 27, "مبعث", "Mab'ath"),
    ("hijri", 8, 15, "ولادت حضرت قائم", "Birth of Imam Mahdi"),
    ("hijri", 9, 21, "شهادت امام علی", "Martyrdom of Imam Ali"),
    ("hijri", 10, 1, "عید فطر", "Eid al-Fitr"),
    ("hijri", 10, 2, "تعطیل به مناسبت عید فطر", "Eid al-Fitr holiday"),
    ("hijri", 10, 25, "شهادت امام جعفر صادق", "Martyrdom of Imam Sadegh"),
    ("hijri", 12, 10, "عید قربان", "Eid al-Adha"),
    ("hijri", 12, 18, "عید غدیر", "Eid al-Ghadir"),
)


def upgrade() -> None:
    table = sa.table(
        "holiday_rules",
        sa.column("region", sa.String),
        sa.column("calendar", sa.String),
        sa.column("month", sa.Integer),
        sa.column("day", sa.Integer),
        sa.column("title_fa", sa.String),
        sa.column("title_en", sa.String),
        sa.column("active", sa.Boolean),
        schema="platform",
    )
    op.bulk_insert(
        table,
        [
            {
                "region": "IR",
                "calendar": c,
                "month": m,
                "day": d,
                "title_fa": fa,
                "title_en": en,
                "active": True,
            }
            for c, m, d, fa, en in RULES
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM platform.holiday_rules WHERE region = 'IR'")
