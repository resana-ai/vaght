"""Installed products on the real Core over Postgres, Valkey and Mailpit: a product's service token
acts only in orgs that installed the product (403 ``org_not_installed`` elsewhere), installs come
from creating the org through the product's sign-in, an owner, or a staff plan change, and
uninstalling refuses the same token on its very next call. People's own tokens are unaffected."""

import secrets
from typing import Any
from urllib.parse import urlencode

import pytest
from harness import Core, Person, _csrf, authorize, new_org, sign_up
from sqlalchemy import select
from stack import KADR_PLANS

from resana_core.models import AuditEvent, OutboxEvent

pytestmark = pytest.mark.integration

V1 = "/platform/v1"


async def _events(core: Core, event_type: str, key: str) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.key == key).order_by(OutboxEvent.id)
            )
        ).all()
    return [dict(r.payload["data"]) for r in rows if r.payload.get("type") == event_type]


async def _audit(core: Core, org_id: str, action: str) -> list[AuditEvent]:
    async with core.rt.sessionmaker() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.org_id == org_id, AuditEvent.action == action)
            .order_by(AuditEvent.id)
        )
        return list(rows.all())


async def _installed(core: Core, person: Person, org_id: str) -> dict[str, str]:
    listed = await core.http.get(f"{V1}/orgs/{org_id}/products", headers=person.auth())
    assert listed.status_code == 200, listed.text
    return {item["product"]: item["source"] for item in listed.json()["items"]}


def _refused(response: Any, product: str) -> None:
    assert response.status_code == 403, response.text
    body = response.json()
    assert body["type"].endswith("/org_not_installed")
    assert body["product"] == product


async def test_service_tokens_act_only_in_orgs_that_installed_the_product(core: Core) -> None:
    # product A (Kadr) is installed for org 1 only: its owner created it through Kadr's sign-in
    kadr_owner = await sign_up(core, "Install Kadr Owner")
    org1 = await new_org(core, kadr_owner, f"Kadr Side {secrets.token_hex(3)}", install=False)
    fori_owner = await sign_up(core, "Install Fori Owner", client_id="fori")
    org2 = await new_org(core, fori_owner, f"Fori Side {secrets.token_hex(3)}", install=False)
    assert await _installed(core, kadr_owner, org1) == {"kadr": "org_created"}
    assert await _installed(core, fori_owner, org2) == {"fori": "org_created"}

    kadr = {"Authorization": f"Bearer {await core.service_token('kadr')}"}
    assert (await core.http.get(f"{V1}/orgs/{org1}", headers=kadr)).status_code == 200
    _refused(await core.http.get(f"{V1}/orgs/{org2}", headers=kadr), "kadr")
    # the org named by header, query (org_id, tenant) or body is checked the same way
    named = await core.http.get(f"{V1}/connections", headers={**kadr, "X-Resana-Org": org1})
    assert named.status_code == 200, named.text
    _refused(
        await core.http.get(f"{V1}/connections", headers={**kadr, "X-Resana-Org": org2}), "kadr"
    )
    _refused(await core.http.get(f"{V1}/webhooks", params={"org_id": org2}, headers=kadr), "kadr")
    _refused(
        await core.http.get(f"{V1}/entitlements", params={"tenant": org2}, headers=kadr), "kadr"
    )
    _refused(
        await core.http.post(
            f"{V1}/usage",
            json={"org_id": org2, "unit": "jobs", "quantity": 1},
            headers={**kadr, "Idempotency-Key": secrets.token_hex(8)},
        ),
        "kadr",
    )

    # people's tokens are unaffected: Fori's owner signed in through Kadr still reads their org
    through_kadr = await authorize(core, fori_owner.browser, "kadr-web")
    own = await core.http.get(
        f"{V1}/orgs/{org2}", headers={"Authorization": f"Bearer {through_kadr}"}
    )
    assert own.status_code == 200, own.text
    assert (await core.http.get(f"{V1}/orgs/{org1}", headers=kadr_owner.auth())).status_code == 200

    # nor does a product see people of orgs that did not install it (the test product holds
    # core.people:read and is installed in neither org)
    other = {"Authorization": f"Bearer {await core.service_token('testprod-api')}"}
    person = f"{V1}/users/{kadr_owner.user_id}"
    assert (await core.http.get(person, headers=kadr)).status_code == 200
    assert (await core.http.get(person, headers=other)).status_code == 404

    installed = await _events(core, "core.product.installed", f"{org1}:kadr")
    assert installed == [{"org_id": org1, "product": "kadr", "source": "org_created"}]
    trail = await _audit(core, org1, "product.installed")
    assert [(a.subject, a.meta, a.actor["id"]) for a in trail] == [
        ("kadr", {"source": "org_created"}, kadr_owner.user_id)
    ]


async def test_uninstalling_refuses_the_same_token_on_its_next_call(core: Core) -> None:
    owner = await sign_up(core, "Uninstall Owner")
    org = await new_org(core, owner, f"Uninstall {secrets.token_hex(3)}", install=False)
    token = await core.service_token("kadr")
    kadr = {"Authorization": f"Bearer {token}", "X-Resana-Org": org}
    assert (await core.http.get(f"{V1}/orgs/{org}/members", headers=kadr)).status_code == 200

    removed = await core.http.delete(f"{V1}/orgs/{org}/products/kadr", headers=owner.auth())
    assert removed.status_code == 204, removed.text
    _refused(await core.http.get(f"{V1}/orgs/{org}/members", headers=kadr), "kadr")
    assert await _installed(core, owner, org) == {}
    assert await _events(core, "core.product.uninstalled", f"{org}:kadr") == [
        {"org_id": org, "product": "kadr"}
    ]
    trail = await _audit(core, org, "product.uninstalled")
    assert [(a.subject, a.actor["id"]) for a in trail] == [("kadr", owner.user_id)]
    again = await core.http.delete(f"{V1}/orgs/{org}/products/kadr", headers=owner.auth())
    assert again.status_code == 404

    # only the org's owners and admins install; others do not even see the org
    stranger = await sign_up(core, "Install Stranger")
    squat = await core.http.put(f"{V1}/orgs/{org}/products/kadr", headers=stranger.auth())
    assert squat.status_code == 404
    back = await core.http.put(f"{V1}/orgs/{org}/products/kadr", headers=owner.auth())
    assert back.status_code == 201, back.text
    assert back.json()["source"] == "owner"
    same = await core.http.put(f"{V1}/orgs/{org}/products/kadr", headers=owner.auth())
    assert same.status_code == 200
    assert (await core.http.get(f"{V1}/orgs/{org}/members", headers=kadr)).status_code == 200
    # a product installs or removes nothing itself, not even in an org it is installed in
    refused = await core.http.delete(f"{V1}/orgs/{org}/products/kadr", headers=kadr)
    assert refused.status_code == 403, refused.text
    unknown = await core.http.put(f"{V1}/orgs/{org}/products/nothing", headers=owner.auth())
    assert unknown.status_code == 404


async def test_signing_in_through_a_product_and_staff_plan_changes_install_it(
    core: Core, staff: Person
) -> None:
    # an org created on the way back to Pazira's sign-in starts with Pazira installed
    person = await sign_up(core, "Web Org Maker", client_id="fori")
    resume = "/oauth/authorize?" + urlencode(
        {"client_id": "pazira", "response_type": "code", "state": "s"}
    )
    name = f"Web Made {secrets.token_hex(3)}"
    page = await person.browser.get("/orgs/new", params={"next": resume})
    assert page.status_code == 200, page.text[:300]
    made = await person.browser.post(
        "/orgs/new", data={"name": name, "csrf": _csrf(page.text), "next": resume}
    )
    assert made.status_code == 303, made.text[:300]
    assert made.headers["location"] == resume
    mine = await core.http.get(f"{V1}/me/orgs", headers=person.auth())
    org = next(o["id"] for o in mine.json()["items"] if o["name"] == name)
    assert await _installed(core, person, org) == {"pazira": "org_created"}

    # staff moving the org to a Kadr plan installs Kadr
    kadr = {"Authorization": f"Bearer {await core.service_token('kadr')}"}
    registered = await core.http.put(f"{V1}/products/kadr", json=KADR_PLANS, headers=kadr)
    assert registered.status_code == 200, registered.text
    _refused(await core.http.get(f"{V1}/orgs/{org}", headers=kadr), "kadr")
    moved = await core.http.post(
        f"{V1}/orgs/{org}/subscription",
        json={"product": "kadr", "plan_id": "kadr-team"},
        headers=staff.auth(),
    )
    assert moved.status_code == 200, moved.text
    assert await _installed(core, person, org) == {"pazira": "org_created", "kadr": "plan_change"}
    assert (await core.http.get(f"{V1}/orgs/{org}", headers=kadr)).status_code == 200
