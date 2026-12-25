from typing import Any

import pytest
from httpx import AsyncClient

from vaght_api.security import Principal, current_principal

from .conftest import ORG, event_type, guest, onboard, slots

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_agenda_only_reads_its_linked_time(
    client: AsyncClient, anon: AsyncClient, app: Any
) -> None:
    await onboard(client)
    event = await event_type(client)
    ref = "pazira:agd_1"
    link = await client.post(
        "/v1/scheduling-links", json={"event_type_id": event["id"], "external_ref": ref}
    )
    assert link.status_code == 201, link.text
    token = link.json()["url"].rsplit("/", 1)[-1]
    times = await slots(anon, event["id"])
    booked = await anon.post(
        f"/v1/public/links/{token}/select",
        json={"start": times[0]["start"], "guest": guest()},
    )
    assert booked.status_code == 201, booked.text
    data = booked.json()
    path = f"/v1/partners/pazira/bookings/{data['id']}"
    params = {"external_ref": ref}
    assert (await client.get(path, params=params)).status_code == 403

    def service(org: str = ORG) -> Principal:
        return Principal(
            sub="pazira-api",
            scopes=frozenset({"vaght.agenda:read"}),
            org_id=org,
            kind="service",
            client_id="pazira-api",
            product="pazira",
        )

    app.dependency_overrides[current_principal] = service
    assert (await client.get(path, params=params)).json() == {
        "booking_id": data["id"],
        "status": "confirmed",
        "starts_at": data["start"],
        "ends_at": data["end"],
    }
    assert (await client.get(path, params={"external_ref": "pazira:agd_2"})).status_code == 404
    app.dependency_overrides[current_principal] = lambda: service("org_other")
    assert (await client.get(path, params=params)).status_code == 404
