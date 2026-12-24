"""The model catalog synced from OpenRouter's live listings (``/models`` and
``/embeddings/models``: public, no key, no model tokens) into ``platform.ai_models``."""

import pytest
from harness import Core
from sqlalchemy import func, select, text

from resana_core.ai import catalog
from resana_core.ai.layer import CATALOG_LOCK
from resana_core.models import AiModel

pytestmark = pytest.mark.integration


async def _synced(core: Core) -> dict[str, AiModel]:
    async with core.rt.sessionmaker() as session:
        rows = (await session.scalars(select(AiModel).where(AiModel.active.is_(True)))).all()
    return {r.id: r for r in rows}


async def test_the_live_catalog_lands_in_the_database(core: Core) -> None:
    rt = core.rt
    fresh = await catalog.sync(
        rt.sessionmaker, rt.http, rt.settings.ai_openrouter_base_url, lock=CATALOG_LOCK
    )
    assert fresh.source == "openrouter"
    rows = await _synced(core)
    chat = [r for r in rows.values() if r.kind == "chat"]
    embedding = [r for r in rows.values() if r.kind == "embedding"]
    assert len(chat) > 50
    assert any(r.free for r in chat)
    assert embedding, "the embeddings listing parsed (its modalities are objects)"
    assert all(isinstance(m, str) for r in embedding for m in r.input_modalities)
    assert any("text" in r.input_modalities for r in embedding)
    assert any("tools" in r.parameters for r in chat)
    assert {m.id for m in fresh.embedding()} == {r.id for r in embedding}

    # the next process routes on what was persisted
    loaded = await _load(core)
    assert len(loaded) == len(rows)
    assert loaded.source == "database"


async def _load(core: Core) -> catalog.Catalog:
    async with core.rt.sessionmaker() as session:
        return await catalog.load(session)


async def test_a_replica_that_finds_the_lock_taken_leaves_the_rows_alone(core: Core) -> None:
    rt = core.rt
    await catalog.sync(rt.sessionmaker, rt.http, rt.settings.ai_openrouter_base_url)
    async with rt.sessionmaker() as session:
        before = await session.scalar(select(func.max(AiModel.synced_at)))
    async with rt.sessionmaker() as holder, holder.begin():
        await holder.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": CATALOG_LOCK})
        fetched = await catalog.sync(
            rt.sessionmaker, rt.http, rt.settings.ai_openrouter_base_url, lock=CATALOG_LOCK
        )
        assert len(fetched) > 50  # it still read the listing for its own router
        async with rt.sessionmaker() as session:
            during = await session.scalar(select(func.max(AiModel.synced_at)))
        assert during == before
    # the lock was transaction-scoped: nothing is left behind on any connection
    async with rt.sessionmaker() as session:
        held = await session.scalar(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = :low"),
            {"low": CATALOG_LOCK & 0xFFFFFFFF},
        )
    assert held == 0
