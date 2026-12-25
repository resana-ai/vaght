"""A value in the address of a route can never lead a tool to another route."""

from types import SimpleNamespace
from typing import Any

import pytest

from vaght_api.mcp import ToolError, registry
from vaght_api.mcp.actions import ACTIONS
from vaght_api.mcp.registry import _parts, inputs, run

WITH_ADDRESS = [a for a in ACTIONS if any(f.place == "path" for f in inputs(a))]
WRONG = [
    "", ".", "..", "../", "x/../../other", "%2e%2e%2f", "%2e%2e", "a/b", "a\\b", "a?b=1", "a#b", "a;b",
    "a b", " a", "a\n", "a\x00", "{x}", "@other", "پنهان", "۱۲", ["a/b"],
]  # fmt: skip


@pytest.fixture
def reached(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Everything a call could do after the check: who asks, the card for the person, the route."""
    seen: list[str] = []

    def note(what: str) -> Any:
        def call(*_: Any, **__: Any) -> Any:
            seen.append(what)
            raise RuntimeError(what)

        return call

    monkeypatch.setattr(registry, "_caller", note("caller"))
    monkeypatch.setattr(registry, "gate", note("card"))
    monkeypatch.setattr(registry, "httpx", SimpleNamespace(AsyncClient=note("route")))
    return seen


def given(action: Any, name: str, value: Any) -> dict[str, Any]:
    return {f.name: "ok_1" for f in inputs(action) if f.place == "path"} | {name: value}


def test_there_are_tools_with_an_address() -> None:
    assert len(WITH_ADDRESS) >= 5


@pytest.mark.anyio
@pytest.mark.parametrize("action", WITH_ADDRESS, ids=lambda a: a.name)
async def test_a_value_that_changes_the_address_is_refused_first(
    action: Any, reached: list[str]
) -> None:
    deps: Any = SimpleNamespace(settings=SimpleNamespace(web_url="https://product.test"))
    ctx: Any = SimpleNamespace()
    for field in inputs(action):
        if field.place != "path":
            continue
        for value in WRONG:
            values = given(action, field.name, value)
            with pytest.raises(ToolError, match=f"validation-error: {field.name}:"):
                await run(deps, action, ctx, values, frozenset(), frozenset(), frozenset())
    assert reached == []  # no card was made and no route was called
    with pytest.raises(RuntimeError, match="caller"):  # a real id goes on
        await run(deps, action, ctx, given(action, "", None), frozenset(), frozenset(), frozenset())


def test_assistant_link_encodes_the_same_reference_as_the_api() -> None:
    action = next(a for a in ACTIONS if a.name == "get_booking")
    values = {"booking_id": "item:42", "q": "دو کلمه"}
    assert _parts(action, values) == {"booking_id": "item%3A42"}
    assert registry._fill(action.page, values) == "/app/bookings/item%3A42"


def test_a_real_value_stays_what_it_is() -> None:
    for action in WITH_ADDRESS:
        for value in ("evt_06HASH4W45SBH38031QXPJZ01M", "excel-basic", "a.b", "2026-10-03"):
            names = [f for f in inputs(action) if f.place == "path"]
            assert _parts(action, {f.name: value for f in names}) == {
                f.source: value for f in names
            }
