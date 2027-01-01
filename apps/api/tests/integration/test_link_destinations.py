"""Use the link guest's matching contact for each channel, recorded by the test platform."""

import pytest
from httpx import AsyncClient

from vaght_api.platform.fake import FakePlatform

from .conftest import event_type, onboard

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
CONTACT = {"phone": "۰۹۳۵۱۱۱۲۲۳۳", "email": "guest@example.test"}


async def make_link(client: AsyncClient, prefill: dict[str, str]) -> str:
    await onboard(client)
    event = await event_type(client)
    response = await client.post(
        "/v1/scheduling-links", json={"event_type_id": event["id"], "prefill": prefill}
    )
    assert response.status_code == 201
    return f"/v1/scheduling-links/{response.json()['id']}"


@pytest.mark.parametrize(
    ("sms", "request_body", "channel", "destination"),
    [
        (False, {}, "email", "guest@example.test"),
        (True, {}, "sms", "+989351112233"),
        (True, {"channel": "email"}, "email", "guest@example.test"),
        (True, {"channel": "sms"}, "sms", "+989351112233"),
        (True, {"to": "second@example.test"}, "email", "second@example.test"),
        (True, {"to": "۰۹۱۲۱۲۳۴۵۶۷"}, "sms", "+989121234567"),
    ],
)
async def test_send_uses_the_address_for_the_chosen_channel(
    client: AsyncClient,
    platform: FakePlatform,
    sms: bool,
    request_body: dict[str, str],
    channel: str,
    destination: str,
) -> None:
    link = await make_link(client, CONTACT)
    platform.caps.sms = sms
    before = len(platform.messages)
    response = await client.post(f"{link}/send", json=request_body)
    assert response.status_code == 200
    assert response.json()["channel"] == channel
    assert response.json()["sent_count"] == 1
    [sent] = platform.messages[before:]
    assert sent["channel"] == channel
    assert sent["to"] == destination
    assert sent["id"] == response.json()["message_id"]


@pytest.mark.parametrize(
    ("prefill", "request_body"),
    [
        ({}, {}),
        ({"phone": CONTACT["phone"]}, {"channel": "email"}),
        ({"email": CONTACT["email"]}, {"channel": "sms"}),
        (CONTACT, {"channel": "email", "to": "09121234567"}),
        (CONTACT, {"channel": "sms", "to": "second@example.test"}),
        (CONTACT, {"to": "  "}),
    ],
)
async def test_missing_or_mismatched_address_does_not_consume_a_send(
    client: AsyncClient,
    platform: FakePlatform,
    prefill: dict[str, str],
    request_body: dict[str, str],
) -> None:
    link = await make_link(client, prefill)
    before = len(platform.messages)
    response = await client.post(f"{link}/send", json=request_body)
    assert response.status_code == 422
    assert len(platform.messages) == before
    assert (await client.get(link)).json()["sent_count"] == 0
    retry = await client.post(f"{link}/send", json={"to": "confirmed@example.test"})
    assert retry.status_code == 200
    assert retry.json()["sent_count"] == 1
    assert platform.messages[-1]["to"] == "confirmed@example.test"
