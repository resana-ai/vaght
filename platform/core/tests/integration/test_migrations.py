"""Alembic on real Postgres, in a database of its own: an empty database goes to head, back down to
0008 and up again, and head matches the models, so a model change without its migration fails."""

import asyncio
import secrets
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from resana_core.db import SCHEMA
from resana_core.models import Base

ROOT = Path(__file__).resolve().parents[2]


def _plain(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(url: str, statement: str) -> None:
    connection = await asyncpg.connect(_plain(url))
    try:
        await connection.execute(statement)
    finally:
        await connection.close()


async def _current(url: str) -> str | None:
    connection = await asyncpg.connect(_plain(url))
    try:
        return await connection.fetchval(f"SELECT version_num FROM {SCHEMA}.alembic_version")
    finally:
        await connection.close()


def _include(obj: Any, name: str | None, kind: str, reflected: bool, compare_to: Any) -> bool:
    return not (kind == "table" and name == "alembic_version")


def _differences(connection: Connection) -> list[Any]:
    context = MigrationContext.configure(
        connection,
        opts={
            "include_schemas": True,
            "version_table_schema": SCHEMA,
            "include_object": _include,
            "compare_type": True,
        },
    )
    return list(compare_metadata(context, Base.metadata))


async def _drift(url: str) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(_differences)
    finally:
        await engine.dispose()


@pytest.fixture
def database(postgres: str) -> Any:
    name = f"migrations_{secrets.token_hex(4)}"
    asyncio.run(_admin(postgres, f'CREATE DATABASE "{name}"'))
    yield make_url(postgres).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(postgres, f'DROP DATABASE "{name}" WITH (FORCE)'))


def test_empty_to_head_down_to_0008_and_up_again(database: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", database)
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None

    command.upgrade(config, "head")
    assert asyncio.run(_current(database)) == head
    assert asyncio.run(_drift(database)) == []

    command.downgrade(config, "0008")
    assert asyncio.run(_current(database)) == "0008"
    # the comparison sees the schema: at 0008 the later tables are missing
    assert asyncio.run(_drift(database))

    command.upgrade(config, "head")
    assert asyncio.run(_current(database)) == head
    assert asyncio.run(_drift(database)) == []


async def _execute(url: str, *statements: str) -> list[Any]:
    connection = await asyncpg.connect(_plain(url))
    try:
        for statement in statements[:-1]:
            await connection.execute(statement)
        return list(await connection.fetch(statements[-1]))
    finally:
        await connection.close()


def test_0013_installs_the_products_orgs_were_subscribed_to(database: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", database)
    command.upgrade(config, "0012")
    s = SCHEMA
    asyncio.run(
        _execute(
            database,
            f"INSERT INTO {s}.orgs (id, name, slug, created_by) VALUES "
            "('org_paid', 'Paid', 'paid', 'usr_a'), ('org_free', 'Free', 'free', 'usr_b')",
            f"INSERT INTO {s}.products (id, name_fa, name_en, service_client_id, dsr) VALUES "
            "('kadr', 'کادر', 'Kadr', 'kadr', true), ('fori', 'فوری', 'Fori', 'fori-api', true)",
            f"INSERT INTO {s}.plans (id, product, name_fa, name_en, price_month_irr, "
            "price_year_irr, position, is_default, public) VALUES "
            "('kadr-team', 'kadr', 'تیم', 'Team', 1, 10, 1, false, true), "
            "('fori-free', 'fori', 'رایگان', 'Free', 0, 0, 0, true, true)",
            f"INSERT INTO {s}.subscriptions (org_id, product, plan_id, status, period) VALUES "
            "('org_paid', 'kadr', 'kadr-team', 'active', 'month'), "
            "('org_paid', 'fori', 'fori-free', 'cancelled', 'month'), "
            "('org_free', 'fori', 'fori-free', 'active', 'month')",
            "SELECT 1",
        )
    )
    command.upgrade(config, "0013")
    rows = asyncio.run(
        _execute(
            database,
            f"SELECT org_id, product, source FROM {s}.org_products ORDER BY org_id, product",
        )
    )
    # active subscriptions become installs; a cancelled one does not
    assert [tuple(r) for r in rows] == [
        ("org_free", "fori", "subscription"),
        ("org_paid", "kadr", "subscription"),
    ]
    command.downgrade(config, "0012")
    command.upgrade(config, "head")
