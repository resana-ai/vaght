"""A copy of a valid meeting type still has a usable title and address."""

import pytest
from httpx import AsyncClient

from .conftest import event_type, onboard

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize(
    ("language", "slug", "title", "suffix"),
    [
        ("en", "d" * 60, "Design interview", " (copy)"),
        ("fa", "c" * 59, "مشاوره", " (کپی)"),
        ("en", "staff", "Staff review " * 9 + "day", " (copy)"),
        ("fa", "panel", "گفتگو " * 19 + "مشاوره", " (کپی)"),
    ],
)
async def test_duplicate_keeps_long_event_types_editable(
    client: AsyncClient, language: str, slug: str, title: str, suffix: str
) -> None:
    await onboard(client)
    original = await event_type(client, slug=slug, title=title)
    source = "/v1/event-types/" + original["id"]
    for index in (2, 3):
        result = await client.post(source + "/duplicate", headers={"Accept-Language": language})
        assert result.status_code == 201
        copy = result.json()
        assert copy["slug"] == f"{slug[:58]}-{index}"
        assert copy["status"] == "hidden"
        assert copy["title"] == title[: 120 - len(suffix)].rstrip() + suffix
        assert copy["locations"] == original["locations"]
        path = "/v1/event-types/" + copy["id"]
        saved = await client.patch(
            path,
            headers={"If-Match": result.headers["etag"]},
            json={"slug": copy["slug"], "title": copy["title"], "description": "Revised"},
        )
        assert saved.status_code == 200
        assert (await client.get(path)).json()["description"] == "Revised"
    unchanged = (await client.get(source)).json()
    assert (unchanged["slug"], unchanged["title"]) == (slug, title)
