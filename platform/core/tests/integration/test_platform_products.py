"""The calls Fori, Moaref, Pazira and Niroo make, in the shapes each one sends, against the real
Core over Postgres, Valkey and Mailpit. Fori's plans and notification templates come from its own
manifest (``deploy/products/fori.yaml``, synced from Fori's repository), as Core loads it at
start. SMS goes through the e-mail gateway and is read back from Mailpit."""

import hashlib
import secrets
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from harness import Core, Person, accept_invitation, authorize, new_org, service, sign_up

pytestmark = pytest.mark.integration

V1 = "/platform/v1"


async def _owner_with_org(core: Core, name: str) -> tuple[Person, str]:
    person = await sign_up(core, name)
    org = await new_org(core, person, f"{name} Co")
    return person, org


async def test_fori_entitlements_usage_and_staff_plan_change(core: Core, staff: Person) -> None:
    _, org = await _owner_with_org(core, "Fori Owner")
    fori = await service(core, "fori-api")

    trial = await core.http.get(f"{V1}/entitlements", params={"org_id": org}, headers=fori)
    assert trial.status_code == 200, trial.text
    assert trial.json()["plan"] == "trial"
    assert trial.json()["limits"]["active_branches"] == 3
    assert trial.json()["features"] == []

    used = await core.http.post(
        f"{V1}/usage",
        json={"metric": "reports_exported", "quantity": 2, "org_id": org},
        headers={**fori, "Idempotency-Key": "u-1"},
    )
    assert used.status_code == 202
    assert used.json()["replayed"] is False
    again = await core.http.post(
        f"{V1}/usage",
        json={"metric": "reports_exported", "quantity": 2, "org_id": org},
        headers={**fori, "Idempotency-Key": "u-1"},
    )
    assert again.json()["replayed"] is True

    refused = await core.http.post(
        f"{V1}/orgs/{org}/subscription",
        json={"product": "fori", "plan_id": "fori-chain"},
        headers=(await sign_up(core, "Not Staff")).auth(),
    )
    assert refused.status_code == 403
    moved = await core.http.post(
        f"{V1}/orgs/{org}/subscription",
        json={"product": "fori", "plan_id": "fori-chain"},
        headers=staff.auth(),
    )
    assert moved.status_code == 200, moved.text
    chain = (await core.http.get(f"{V1}/entitlements", params={"org_id": org}, headers=fori)).json()
    assert chain["plan"] == "chain"
    assert chain["limits"]["active_branches"] == -1  # Fori's manifest writes "no cap" as -1
    assert chain["limits"]["open_requisitions"] == 100
    assert set(chain["features"]) == {
        "region_manager",
        "rules_report",
        "custom_templates",
        "api",
        "mcp",
        "webhooks",
        "sms_wallet",
    }
    assert chain["usage"]["reports_exported"] == 2


async def test_fori_notifies_members_and_texts_applicants(core: Core) -> None:
    owner, org = await _owner_with_org(core, "Fori Manager")
    fori = await service(core, "fori-api", org)

    sent = await core.http.post(
        f"{V1}/notifications",
        json={
            "user_ids": [owner.user_id],
            "kind": "fori.slot_booked",
            "title": {"fa": "نوبت رزرو شد", "en": "A slot was booked"},
            "link": "https://fori.resana.test/slots",
        },
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert sent.status_code == 202, sent.text
    templated = await core.http.post(
        f"{V1}/notifications",
        json={
            "recipient": {"user_id": owner.user_id},
            "template": "fori.offer_accepted",
            "data": {"offer_id": "offer_1"},
            "channels": ["in_app"],
            "org_id": org,
        },
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert templated.status_code == 202, templated.text
    assert templated.json()["id"]
    inbox = (await core.http.get(f"{V1}/notifications", headers=owner.auth())).json()
    titles = {n["title"] for n in inbox["items"]}
    assert {"A slot was booked", "A job offer was accepted"} <= titles or {
        "نوبت رزرو شد",
        "پیشنهاد کار پذیرفته شد",
    } <= titles
    assert inbox["unread"] >= 2

    texted = await core.http.post(
        f"{V1}/messages",
        json={
            "channel": "sms",
            "to": "09121234567",
            "subject": "Interview",
            "body": "Your interview is tomorrow at 10",
            "locale": "en",
            "transactional": True,
            "retain_recipient": False,
        },
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert texted.status_code == 202, texted.text
    message_id = texted.json()["id"]
    await core.deliver_mail()
    caught = await core.mailpit.texts_to("989121234567@sms.resana.test")
    assert any("interview is tomorrow" in (m.get("Text") or "") for m in caught)
    status = await core.http.get(f"{V1}/messages/{message_id}", headers=fori)
    assert status.json()["status"] in ("sent", "delivered")
    ent = (await core.http.get(f"{V1}/entitlements", headers=fori)).json()
    assert ent["usage"]["sms"] >= 1  # Core meters SMS itself


async def test_a_person_lists_notifications_of_every_org_or_of_one(core: Core) -> None:
    person = await sign_up(core, "Two Orgs")
    first = await new_org(core, person, "First Org")
    second = await new_org(core, person, "Second Org")
    for org, title in ((first, "From the first"), (second, "From the second")):
        sent = await core.http.post(
            f"{V1}/notifications",
            json={"recipient": {"user_id": person.user_id}, "data": {"title": title}},
            headers={
                **await service(core, "pazira-api", org),
                "Idempotency-Key": secrets.token_hex(8),
            },
        )
        assert sent.status_code == 202, sent.text
    bearer = {"Authorization": f"Bearer {person.token}"}

    async def titles(headers: dict[str, str], **params: str) -> set[str]:
        listed = await core.http.get(f"{V1}/notifications", headers=headers, params=params)
        assert listed.status_code == 200, listed.text
        return {n["title"] for n in listed.json()["items"]}

    assert await titles(bearer) == {"From the first", "From the second"}
    assert await titles({**bearer, "X-Resana-Org": first}) == {"From the first"}
    assert await titles(bearer, org_id=second) == {"From the second"}


async def test_a_template_prints_the_org_and_dates_in_the_reader_language(core: Core) -> None:
    person = await sign_up(core, "Dated Reader")
    org = await new_org(core, person, "Kavir Steel")
    testprod = await service(core, "testprod-api", org)
    data = {"candidate": "Sara", "starts_at": "2026-12-08T10:30:00Z", "reply_by": "2026-12-10"}
    for locale in ("en", "fa"):
        sent = await core.http.post(
            f"{V1}/notifications",
            json={
                "recipient": {"user_id": person.user_id, "locale": locale},
                "template": "interview_booked",
                "data": data,
                "channels": ["in_app"],
            },
            headers={**testprod, "Idempotency-Key": secrets.token_hex(8)},
        )
        assert sent.status_code == 202, sent.text
    listed = await core.http.get(f"{V1}/notifications", headers=person.auth(org))
    copy = {(n["title"], n["body"]) for n in listed.json()["items"]}
    assert copy == {
        (
            "An interview at Kavir Steel",
            "Sara on December 8, 2026, 14:00; reply by December 10, 2026",
        ),
        ("مصاحبه در Kavir Steel", "Sara در ۱۷ آذر ۱۴۰۵، ۱۴:۰۰؛ پاسخ تا ۱۹ آذر ۱۴۰۵"),
    }


async def test_files_by_ticket_url_and_delete(core: Core) -> None:
    _, org = await _owner_with_org(core, "File Keeper")
    fori = await service(core, "fori-api", org)
    payload = b"name,phone\nSara,0912\n"
    ticket = await core.http.post(
        f"{V1}/files",
        json={
            "filename": "export.csv",
            "content_type": "text/csv",
            "size": len(payload),
            "purpose": "export",
            "org_id": org,
        },
        headers=fori,
    )
    assert ticket.status_code == 201, ticket.text
    file_id = ticket.json()["file_id"]
    put = await core.http.put(ticket.json()["upload_url"], content=payload)
    assert put.status_code == 204, put.text
    info = (await core.http.get(f"{V1}/files/{file_id}", headers=fori)).json()
    assert info["purpose"] == "export"
    link = await core.http.get(f"{V1}/files/{file_id}/url", params={"ttl": 60}, headers=fori)
    assert link.json()["ttl"] == 60
    fetched = await core.http.get(link.json()["url"])
    assert fetched.content == payload
    gone = await core.http.delete(f"{V1}/files/{file_id}", headers=fori)
    assert gone.status_code == 204
    assert (await core.http.get(f"{V1}/files/{file_id}", headers=fori)).status_code == 404

    direct = await core.http.post(
        f"{V1}/files/direct",
        files={"file": ("id.txt", b"national id scan", "text/plain")},
        data={"purpose": "new_hire_document", "org_id": org},
        headers=await service(core, "pazira-api", org),
    )
    assert direct.status_code == 201, direct.text
    assert direct.json()["scan"] in ("clean", "skipped", "pending")


async def test_a_product_server_gets_file_links_on_cores_internal_origin(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Product servers in compose or Kubernetes cannot reach CORE_PUBLIC_URL. A service token asks
    for ``for=service`` and gets links on CORE_INTERNAL_URL (default: the public URL); links for
    browsers stay public. (tests/smoke runs the same through a container on the compose network.)"""
    owner, org = await _owner_with_org(core, "Link Keeper")
    fori = await service(core, "fori-api", org)
    public = core.rt.settings.public_url.rstrip("/")
    payload = "کد,نام\n1001,علی\n".encode()
    upload_ticket = {"filename": "staff.csv", "content_type": "text/csv", "size": len(payload)}

    async def ticket(headers: dict[str, str], **params: str) -> httpx.Response:
        return await core.http.post(
            f"{V1}/files", params=params, json=upload_ticket, headers=headers
        )

    unset = await ticket(fori, **{"for": "service"})
    assert unset.status_code == 201, unset.text
    assert unset.json()["upload_url"].startswith(f"{public}/platform/v1/files/")

    # the same Core under another name, as product containers know it (http://core:8080)
    internal = f"http://localhost:{urlsplit(public).port}"
    monkeypatch.setattr(core.rt.settings, "internal_url", f"{internal}/")
    made = await ticket(fori, **{"for": "service"})
    assert made.status_code == 201, made.text
    file_id = made.json()["file_id"]
    assert made.json()["upload_url"].startswith(f"{internal}/platform/v1/files/{file_id}/content?")
    async with httpx.AsyncClient(timeout=60) as product:  # the link is the only credential
        assert (await product.put(made.json()["upload_url"], content=payload)).status_code == 204
        link = await core.http.get(
            f"{V1}/files/{file_id}/url", params={"for": "service", "ttl": 60}, headers=fori
        )
        assert link.status_code == 200, link.text
        assert link.json()["for"] == "service"
        assert link.json()["url"].startswith(f"{internal}/platform/v1/files/{file_id}/content?")
        fetched = await product.get(link.json()["url"])
        assert fetched.status_code == 200, fetched.text
        assert hashlib.sha256(fetched.content).digest() == hashlib.sha256(payload).digest()

    browser: dict[str, Any] = (
        await core.http.get(f"{V1}/files/{file_id}/url", headers=fori)
    ).json()
    assert browser["for"] == "browser"
    assert browser["url"].startswith(f"{public}/platform/v1/files/{file_id}/content?")
    plain = await ticket(fori)
    assert plain.json()["upload_url"].startswith(f"{public}/platform/v1/files/")

    # a person's token always gets public links
    token = await authorize(core, owner.browser, "kadr-web", "openid core.files:write")
    person = {"Authorization": f"Bearer {token}", "X-Resana-Org": org}
    refused = await ticket(person, **{"for": "service"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["field"] == "for"
    assert (await ticket(person)).json()["upload_url"].startswith(f"{public}/")
    odd = await core.http.get(f"{V1}/files/{file_id}/url", params={"for": "cdn"}, headers=fori)
    assert odd.status_code == 422


async def test_webhook_alias_and_connection_list(core: Core) -> None:
    _, org = await _owner_with_org(core, "Hook Owner")
    fori = await service(core, "fori-api", org)
    made = await core.http.post(
        f"{V1}/webhooks",
        json={
            "org_id": org,
            "url": f"{core.base_url}/healthz",
            "events": ["fori.job.published"],
        },
        headers=fori,
    )
    assert made.status_code == 201, made.text
    hook = made.json()["id"]
    listed = (await core.http.get(f"{V1}/webhooks", params={"org_id": org}, headers=fori)).json()
    assert hook in {h["id"] for h in listed["items"]}
    paused = await core.http.patch(
        f"{V1}/webhook-subscriptions/{hook}", json={"active": False}, headers=fori
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["active"] is False
    assert (await core.http.delete(f"{V1}/webhooks/{hook}", headers=fori)).status_code == 204
    connections = await core.http.get(
        f"{V1}/connections", params={"org_id": org, "kind": "messenger"}, headers=fori
    )
    assert connections.status_code == 200, connections.text
    assert connections.json()["items"] == []


async def test_pazira_reads_a_fori_hire_only_with_consent(core: Core) -> None:
    _, org = await _owner_with_org(core, "Hire Owner")
    hired = await sign_up(core, "New Hire")
    fori = await service(core, "fori-api", org)
    pazira = await service(core, "pazira-api", org)
    put = await core.http.put(
        f"{V1}/hires/apl-1",
        json={
            "name": "Sara Ahmadi",
            "mobile": "09120000000",
            "position_title": "Cashier",
            "start_date": "2026-12-20",
            "resana_user_id": hired.user_id,
        },
        headers=fori,
    )
    assert put.status_code == 200, put.text
    blocked = await core.http.get(f"{V1}/products/fori/hires/apl-1", headers=pazira)
    assert blocked.status_code == 403
    grant = await core.http.post(
        f"{V1}/grants",
        json={"subject": hired.user_id, "audience": org, "purpose": "pazira.onboarding"},
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert grant.status_code == 201, grant.text
    read = await core.http.get(f"{V1}/products/fori/hires/apl-1", headers=pazira)
    assert read.status_code == 200, read.text
    assert read.json()["name"] == "Sara Ahmadi"
    assert read.json()["consent_grant_id"] == grant.json()["id"]
    other = await core.http.get(
        f"{V1}/products/fori/hires/apl-1", headers=await service(core, "moaref-api", org)
    )
    assert other.status_code == 403  # the grant is for Pazira, not every product
    active = await core.http.get(f"{V1}/products", params={"status": "active"}, headers=pazira)
    assert active.status_code == 200, active.text


async def test_a_grant_can_name_a_hire_of_someone_without_an_account(core: Core) -> None:
    _, org = await _owner_with_org(core, "Ref Owner")
    fori = await service(core, "fori-api", org)
    pazira = await service(core, "pazira-api", org)
    put = await core.http.put(
        f"{V1}/hires/apl-ref",
        json={"name": "Reza Karimi", "mobile": "09121111111", "position_title": "Driver"},
        headers=fori,
    )
    assert put.status_code == 200, put.text
    assert (
        await core.http.get(f"{V1}/products/fori/hires/apl-ref", headers=pazira)
    ).status_code == 403

    no_contact = await core.http.post(
        f"{V1}/grants",
        json={"subject": "hire:fori:apl-ref", "audience": org, "purpose": "pazira.onboarding"},
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert no_contact.status_code == 422, no_contact.text

    grant = await core.http.post(
        f"{V1}/grants",
        json={
            "subject": "hire:fori:apl-ref",
            "contact": "09121111111",
            "audience": org,
            "purpose": "pazira.onboarding",
        },
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert grant.status_code == 201, grant.text
    assert grant.json()["subject"] == "hire:fori:apl-ref"
    read = await core.http.get(f"{V1}/products/fori/hires/apl-ref", headers=pazira)
    assert read.status_code == 200, read.text
    assert read.json()["consent_grant_id"] == grant.json()["id"]

    unknown = await core.http.post(
        f"{V1}/grants",
        json={"subject": "user:usr_missing", "audience": org, "purpose": "pazira.onboarding"},
        headers={**fori, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert unknown.status_code == 404, unknown.text


async def test_handoff_carries_a_file_to_another_product(core: Core) -> None:
    person = await sign_up(core, "Hand Off")
    ticket = await core.http.post(
        f"{V1}/files",
        json={"filename": "cv.txt", "content_type": "text/plain", "size": 9},
        headers=person.auth(),
    )
    assert ticket.status_code == 201, ticket.text
    await core.http.put(ticket.json()["upload_url"], content=b"my resume")
    started = await core.http.post(
        f"{V1}/products/kadr/handoffs",
        json={"file_id": ticket.json()["file_id"], "purpose": "import_resume"},
        headers=person.auth(),
    )
    assert started.status_code == 201, started.text
    assert started.json()["redirect_url"].endswith(started.json()["id"])
    kadr = await service(core, "kadr")
    claimed = await core.http.get(f"{V1}/handoffs/{started.json()['id']}", headers=kadr)
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["purpose"] == "import_resume"
    assert (await core.http.get(claimed.json()["file_url"])).content == b"my resume"


async def test_labor_law_packs_are_published_by_staff(core: Core, staff: Person) -> None:
    reader = await sign_up(core, "Pack Reader")
    body = {
        "year": 1405,
        "effective_from": "2026-03-21",
        "source_ref": "Supreme Labour Council resolution 1405",
        "reviewed_by": "Resana legal review",
        "values": {"minimum_monthly_wage_irr": 104000000, "housing_allowance_irr": 9000000},
    }
    refused = await core.http.post(
        f"{V1}/reference/labor-law/packs", json=body, headers=reader.auth()
    )
    assert refused.status_code == 403
    published = await core.http.post(
        f"{V1}/reference/labor-law/packs", json=body, headers=staff.auth()
    )
    assert published.status_code == 201, published.text
    version = published.json()["version"]
    assert version.endswith("-1405-r1")
    pazira = await service(core, "pazira-api")
    listed = await core.http.get(
        f"{V1}/reference/labor-law/packs", params={"year": 1405}, headers=pazira
    )
    assert listed.json()["items"][0]["version"] == version
    one = await core.http.get(f"{V1}/reference/labor-law/packs/{version}", headers=pazira)
    assert one.json()["values"]["minimum_monthly_wage_irr"] == 104000000
    holidays = await core.http.get(
        f"{V1}/reference/holidays", params={"year": 1405}, headers=pazira
    )
    assert holidays.status_code == 200, holidays.text


async def test_moaref_product_roles_and_applications(core: Core) -> None:
    owner, org = await _owner_with_org(core, "Roles Owner")
    member = await sign_up(core, "Team Member")
    invite = await core.http.post(
        f"{V1}/orgs/{org}/invitations",
        json={"email": member.email, "role": "viewer"},
        headers=owner.auth(org),
    )
    assert invite.status_code == 201, invite.text
    await accept_invitation(core, member)
    members = (await core.http.get(f"{V1}/orgs/{org}/members", headers=owner.auth(org))).json()
    assert member.user_id in {m["user_id"] for m in members["items"]}
    roles = await core.http.put(
        f"{V1}/orgs/{org}/members/{member.user_id}/product-roles",
        json={"product": "moaref", "roles": ["moaref_program_admin"]},
        headers=owner.auth(org),
    )
    assert roles.status_code == 200, roles.text
    read = await core.http.get(
        f"{V1}/orgs/{org}/members/{member.user_id}/product-roles",
        headers=await service(core, "moaref-api", org),
    )
    assert read.json()["roles"] == ["moaref_program_admin"]


@pytest.mark.anyio
async def test_host_manifest_keeps_internal_agent_scopes_private(core: Core) -> None:
    import asyncio
    from pathlib import Path

    from resana_core import registry
    from resana_core.services import oauth

    path = Path(__file__).parents[4] / "deploy/resana/product.yaml"
    manifest = await asyncio.to_thread(registry.load_file, path, {})
    internal = {s.name for s in manifest.scope_specs() if s.agent and not s.outside}
    shared = {s.name for s in manifest.scope_specs() if s.agent and s.outside}
    assert internal
    assert shared
    async with core.rt.sessionmaker() as session:
        product = await registry.apply(session, manifest, core.rt.settings, source="file")
        await session.flush()
        await session.refresh(product)
        assert set(product.agent_scopes) == internal | shared
        assert set(registry.outside_scopes(product)) == shared
        consent = await oauth.agent_scopes(session)
        assert shared <= consent
        assert internal.isdisjoint(consent)
