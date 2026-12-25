"""The booking-only room endpoint and its error handling."""

import json
from collections.abc import Callable

import httpx
import pytest

from vaght_api.platform.fake import FakePlatform
from vaght_api.services import sohbat
from vaght_api.settings import Settings

pytestmark = pytest.mark.anyio

ORG = "org_06H887JC6XSD1FSMZQ6DEA9HM8"
Handler = Callable[[httpx.Request], httpx.Response]


def settings(**over: object) -> Settings:
    base: dict[str, object] = {"sohbat_enabled": True, "sohbat_url": "http://sohbat.test"}
    return Settings(**{**base, **over})  # type: ignore[arg-type]


async def room(
    handler: Handler, **over: object
) -> tuple[dict[str, str] | None, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    made = await sohbat.create_room(
        settings(**over),
        FakePlatform(),
        tenant_id=ORG,
        booking_id="bkg_1",
        title="مشاوره",
        start_iso="2026-12-20T06:30:00Z",
        event_type_id="et_support",
        interviewer_id="usr_interviewer",
        transport=httpx.MockTransport(route),
    )
    return made, seen


async def test_a_room_is_created_with_the_booking_without_candidate_details() -> None:
    made, seen = await room(
        lambda _r: httpx.Response(201, json={"id": "lvs_1", "room_url": "https://s.test/r/1"})
    )
    assert made == {"id": "lvs_1", "room_url": "https://s.test/r/1"}
    (request,) = seen
    sent = json.loads(request.content)
    assert request.url.path == "/v1/integrations/vaght/rooms"
    assert sent["booking_id"] == "bkg_1" and sent["interviewer_id"] == "usr_interviewer"
    assert sent["event_type_id"] == "et_support" and sent["previous_booking_id"] is None
    assert "external_ref" not in sent
    assert request.headers["x-resana-org"] == ORG
    assert request.headers["idempotency-key"] == "vaght-room-bkg_1"
    assert request.headers["authorization"].startswith("Bearer ")


async def test_rescheduling_identifies_the_previous_booking() -> None:
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "lvs_2", "url": "https://s.test/r/2"})

    made = await sohbat.create_room(
        settings(),
        FakePlatform(),
        tenant_id=ORG,
        booking_id="bkg_9",
        title="x",
        start_iso="2026-12-20T06:30:00Z",
        event_type_id="et_support",
        interviewer_id="usr_interviewer",
        previous_booking_id="bkg_8",
        transport=httpx.MockTransport(route),
    )
    assert made is not None and made["room_url"] == "https://s.test/r/2"
    assert json.loads(seen[0].content)["previous_booking_id"] == "bkg_8"


async def test_off_by_default_nothing_is_called() -> None:
    made, seen = await room(lambda _r: httpx.Response(500), sohbat_enabled=False)
    assert made is None and seen == []


async def test_a_refusal_is_final_but_a_server_error_is_retried_once() -> None:
    made, seen = await room(lambda _r: httpx.Response(403, json={"detail": "no"}))
    assert made is None and len(seen) == 1
    made, seen = await room(lambda _r: httpx.Response(503))
    assert made is None and len(seen) == 2


async def test_an_unreachable_sohbat_keeps_the_booking() -> None:
    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    made, seen = await room(down)
    assert made is None and len(seen) == 2


async def test_a_partial_room_response_is_left_for_the_worker_to_retry() -> None:
    for partial in ({"room_url": "https://s.test/live/1"}, {"id": "lvs_1"}):
        made, _ = await room(lambda _r, data=partial: httpx.Response(201, json=data))
        assert made is None


async def test_cancelling_a_room_accepts_gone_as_done() -> None:
    codes = iter([204, 404, 500])
    for expected in (True, True, False):
        status = next(codes)
        done = await sohbat.cancel_room(
            settings(),
            FakePlatform(),
            tenant_id=ORG,
            session_id="lvs_1",
            transport=httpx.MockTransport(lambda _r, s=status: httpx.Response(s)),
        )
        assert done is expected
    assert not await sohbat.cancel_room(
        settings(), FakePlatform(), tenant_id=ORG, session_id="", transport=None
    )
