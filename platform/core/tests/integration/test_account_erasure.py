"""Account erasure end to end, on a Core of its own over real Postgres, MinIO and Redpanda.

A person signs in with Dex and leaves data in every corner of Core: a verified phone, an org
membership and relation, a network profile, working hours and a calendar feed, notification
settings and notifications, a calendar event, a grant, an app consent, agent memory, files in
object storage, a marketplace application, a hand-off and an export request. They ask to be
deleted, cancel, ask again; the scheduler's erasure job does nothing until the grace window ends,
then erases the account. Every row is gone or anonymised, every blob is gone from MinIO, their
tokens fail at /userinfo and introspection, ``core.user.deleted`` is on the Kafka topic, products
answer the data request, and running the job again changes nothing.
"""

import base64
import hashlib
import html
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from harness import (
    INTERNAL,
    Core,
    Dex,
    Person,
    accept_invitation,
    answer_dsr,
    authorize_tokens,
    blob_exists,
    kafka_event,
    new_org,
    service,
    sign_up,
)
from sqlalchemy import func, or_, select
from test_company_verification import _national_id
from test_federation import _sign_in

from resana_core import outbox
from resana_core.crypto import contact_hash
from resana_core.models import (
    AuditEvent,
    AuthCode,
    Availability,
    BrowserSession,
    CalendarEvent,
    DsrRequest,
    FederatedIdentity,
    Grant,
    Handoff,
    Invitation,
    MarketApplication,
    Membership,
    MemoryItem,
    Message,
    NetworkProfile,
    Notification,
    NotificationPreference,
    OAuthConsent,
    OneTimeCode,
    OutboxEvent,
    RefreshToken,
    Relation,
    StoredFile,
    User,
)
from resana_core.services import erasure

V1 = "/platform/v1"
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
LOOPBACK = "http://127.0.0.1:33418/callback"


# ---- helpers ----------------------------------------------------------------------------------


def _bearer(token: str, org: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if org:
        headers["X-Resana-Org"] = org
    return headers


def _idem(headers: dict[str, str]) -> dict[str, str]:
    return {**headers, "Idempotency-Key": secrets.token_hex(8)}


def _csrf(page: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', page)
    assert match, "no csrf field in the page"
    return match.group(1)


async def _count(core: Core, model: Any, *where: Any) -> int:
    async with core.rt.sessionmaker() as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def _rows(core: Core, model: Any, *where: Any) -> list[Any]:
    async with core.rt.sessionmaker() as session:
        return list((await session.scalars(select(model).where(*where))).all())


async def _introspect(core: Core, client_id: str, token: str, hint: str | None = None) -> Any:
    data = {"token": token, **({"token_type_hint": hint} if hint else {})}
    for secret in (f"{client_id}-dev-secret", INTERNAL):
        answer = await core.http.post("/oauth/introspect", data=data, auth=(client_id, secret))
        if answer.status_code != 401:
            assert answer.status_code == 200, answer.text
            assert answer.headers["cache-control"] == "no-store"
            return answer.json()
    raise AssertionError(f"{client_id} could not authenticate")


async def _verify_phone(core: Core, token: str) -> str:
    phone = f"0912{secrets.randbelow(10**7):07d}"
    started = await core.http.post(f"{V1}/me/phone", json={"phone": phone}, headers=_bearer(token))
    assert started.status_code == 202, started.text
    await core.deliver_mail()
    texts = await core.mailpit.texts_to(f"98{phone[1:]}@{core.rt.settings.sms_smtp_domain}")
    code = re.search(r"\b(\d{6})\b", texts[0].get("Text") or "")
    assert code, texts[0].get("Text")
    verified = await core.http.post(
        f"{V1}/me/phone/verify", json={"code": code.group(1)}, headers=_bearer(token)
    )
    assert verified.status_code == 200, verified.text
    return f"+98{phone[1:]}"


async def _app_consent(core: Core, browser: httpx.AsyncClient) -> str:
    """A third-party app (dynamic registration) the person allows on the consent screen."""
    registered = await core.http.post(
        "/oauth/register",
        json={"redirect_uris": [LOOPBACK], "client_name": "Erasure test app"},
    )
    assert registered.status_code == 201, registered.text
    client_id = str(registered.json()["client_id"])
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    page = await browser.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": LOOPBACK,
            "scope": "openid profile",
            "state": "s",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert page.status_code == 200, page.text[:400]
    query = re.search(r'name="query" value="([^"]*)"', page.text)
    assert query, "the consent page has no query field"
    allowed = await browser.post(
        "/oauth/consent",
        data={
            "query": html.unescape(query.group(1)),
            "decision": "allow",
            "csrf": _csrf(page.text),
        },
    )
    assert allowed.status_code in (302, 303), allowed.text[:400]
    assert allowed.headers["location"].startswith(LOOPBACK)
    return client_id


# ---- the test ---------------------------------------------------------------------------------


async def test_an_account_is_erased_after_its_grace_window_and_products_are_told(
    s3_core: Core, s3_staff: Person, dex: Dex, minio: dict[str, str], redpanda: str
) -> None:
    core = s3_core
    staff = s3_staff
    who = dex.people["erased"]
    browser = httpx.AsyncClient(base_url=core.base_url, follow_redirects=False, timeout=60)

    # signs in with Dex: an account and a linked sign-in
    landed = await _sign_in(core, dex, browser, who)
    assert landed.status_code in (302, 303), landed.text[:400]
    tokens = await authorize_tokens(core, browser, "kadr-web")
    access, refresh = str(tokens["access_token"]), str(tokens["refresh_token"])
    me = (await core.http.get(f"{V1}/me", headers=_bearer(access))).json()
    uid = str(me.get("sub") or me["id"])
    person = Person(uid, who.email, browser, access)
    phone = await _verify_phone(core, access)

    # an org they own alone: they cannot ask to be erased until someone else owns it too
    org = await new_org(core, person, "Erasure Works")
    refused = await core.http.post(
        f"{V1}/me/dsr", json={"kind": "delete"}, headers=_idem(_bearer(access))
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["type"].endswith("sole_owner")
    assert refused.json()["orgs"] == [{"id": org, "name": "Erasure Works"}]
    partner = await sign_up(core, "Erasure Partner")
    invited = await core.http.post(
        f"{V1}/orgs/{org}/invitations",
        json={"email": partner.email, "role": "owner"},
        headers=person.auth(org),
    )
    assert invited.status_code == 201, invited.text
    await accept_invitation(core, partner)

    kadr = await service(core, "kadr", org)
    fori = await service(core, "fori-api", org)
    related = await core.http.post(
        f"{V1}/authz/relations",
        json={"subject": f"user:{uid}", "relation": "interviewer", "object": "job:erase-1"},
        headers=kadr,
    )
    assert related.status_code in (200, 201, 204), related.text

    # the company is verified and publishes a job; the person applies with a résumé
    asked = await core.http.post(
        f"{V1}/orgs/{org}/verification",
        json={"legal_name": "Erasure Works PJS", "national_id": _national_id()},
        headers=person.auth(org),
    )
    assert asked.status_code == 201, asked.text
    decided = await core.http.post(
        f"{V1}/admin/orgs/{org}/verification", json={"approve": True}, headers=staff.auth()
    )
    assert decided.status_code == 200, decided.text
    job = await core.http.post(
        f"{V1}/jobs",
        json={
            "external_id": f"job-{secrets.token_hex(4)}",
            "title": "Data steward",
            "description_fa": "Look after the records our customers trust us with, full time.",
            "city": "Tehran",
        },
        headers=fori,
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["id"]
    page = await browser.get(f"/jobs/{job_id}")
    applied = await browser.post(
        f"/jobs/{job_id}/apply",
        data={"csrf": _csrf(page.text), "consent": "yes", "cover_letter": "Count me in."},
        files={"resume": ("erased-cv.pdf", PDF, "application/pdf")},
    )
    assert applied.status_code in (302, 303), applied.text[:400]

    # files: a personal one, one handed to another product, and one uploaded for the org
    personal = await core.http.post(
        f"{V1}/files",
        files={"file": ("notes.txt", b"personal notes " * 40, "text/plain")},
        data={"purpose": "notes"},
        headers=_bearer(access),
    )
    assert personal.status_code == 201, personal.text
    personal_id = personal.json()["file_id"]
    for_org = await core.http.post(
        f"{V1}/files",
        files={"file": ("brief.txt", b"org brief " * 40, "text/plain")},
        data={"purpose": "brief"},
        headers=_bearer(access, org),
    )
    assert for_org.status_code == 201, for_org.text
    org_file_id = for_org.json()["file_id"]
    handed = await core.http.post(
        f"{V1}/products/pazira/handoffs",
        json={"file_id": personal_id, "purpose": "contract"},
        headers=_bearer(access),
    )
    assert handed.status_code == 201, handed.text

    # profile, calendar, notifications, consent, grant, agent memory
    profile = await core.http.put(
        f"{V1}/me/network-profile",
        json={
            "headline": "Records keeper",
            "city": "Tehran",
            "skills": ["Python"],
            "summary": "Keeps records tidy.",
            "visible_fields": ["headline", "skills"],
            "discoverable": True,
        },
        headers=_bearer(access),
    )
    assert profile.status_code == 200, profile.text
    hours = await core.http.put(
        f"{V1}/calendar/availability",
        json={"weekly": {"sat": [["09:00", "17:00"]]}, "timezone": "Asia/Tehran"},
        headers=_bearer(access),
    )
    assert hours.status_code == 200, hours.text
    calendar_page = await browser.get("/account/calendar")
    fed = await browser.post("/account/calendar/feed", data={"csrf": _csrf(calendar_page.text)})
    assert fed.status_code in (302, 303), fed.text[:300]
    feed = parse_qs(urlparse(fed.headers["location"]).query)["feed"][0]
    assert (await core.http.get(f"/calendar/feeds/{feed}.ics")).status_code == 200
    prefs_page = await browser.get("/account/notifications")
    prefs = await browser.post(
        "/account/notifications", data={"csrf": _csrf(prefs_page.text), "kind_mention": "on"}
    )
    assert prefs.status_code in (302, 303), prefs.text[:300]
    told = await core.http.post(
        f"{V1}/notifications",
        json={"user_ids": [f"user:{uid}"], "kind": "notice", "title": "Interview tomorrow"},
        headers=_idem(kadr),
    )
    assert told.status_code == 202, told.text
    start = datetime.now(UTC) + timedelta(days=2)
    meeting = await core.http.post(
        f"{V1}/connectors/calendar/create_event",
        json={
            "title": "Interview",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=1)).isoformat(),
            "organizer_user_id": uid,
            "attendee_user_ids": [uid, partner.user_id],
            "send_invites": False,
        },
        headers=_idem(kadr),
    )
    assert meeting.status_code == 200, meeting.text
    event_id = meeting.json()["event_id"]
    granted = await core.http.post(
        f"{V1}/grants",
        json={"org_id": org, "purpose": "application", "user_id": uid, "resource": "job:erase-1"},
        headers=_idem(kadr),
    )
    assert granted.status_code == 201, granted.text
    app_client = await _app_consent(core, browser)
    remembered = await core.http.post(
        f"{V1}/agents/memory",
        json={"agent": "hire-copilot", "key": "tone", "value": "Prefers short answers."},
        headers=person.auth(org),
    )
    assert remembered.status_code == 201, remembered.text
    export = await core.http.post(
        f"{V1}/me/dsr", json={"kind": "access"}, headers=_idem(_bearer(access))
    )
    assert export.status_code == 202, export.text
    assert export.json()["status"] == "open"

    # what the erasure must reach
    hashes = [contact_hash(who.email), contact_hash(phone)]
    assert await _count(core, FederatedIdentity, FederatedIdentity.user_id == uid) == 1
    assert await _count(core, OAuthConsent, OAuthConsent.client_id == app_client) == 1
    assert await _count(core, MarketApplication, MarketApplication.user_id == uid) == 1
    own_files = await _rows(
        core, StoredFile, StoredFile.owner_user_id == uid, StoredFile.org_id.is_(None)
    )
    assert {personal_id} < {f.id for f in own_files}  # notes and the résumé
    keys = [f.storage_key for f in own_files]
    assert all(blob_exists(minio, key) for key in keys)
    org_file = (await _rows(core, StoredFile, StoredFile.id == org_file_id))[0]

    # introspection: live tokens are active for their client and the product they are for
    live = await _introspect(core, "kadr-web", access)
    assert live["active"] is True
    assert live["sub"] == uid
    assert "kadr" in live["aud"]
    assert (await _introspect(core, "kadr", access))["active"] is True
    assert await _introspect(core, "fori-api", access) == {"active": False}
    live_refresh = await _introspect(core, "kadr-web", refresh, "refresh_token")
    assert live_refresh["active"] is True
    assert live_refresh["token_type"] == "refresh_token"
    assert await _introspect(core, "fori-api", refresh) == {"active": False}
    anonymous = await core.http.post("/oauth/introspect", data={"token": access})
    assert anonymous.status_code == 401, anonymous.text
    discovery = (await core.http.get("/.well-known/openid-configuration")).json()
    assert discovery["introspection_endpoint"] == f"{core.base_url}/oauth/introspect"

    # asks on the account page, gets the date by mail, cancels, asks again
    privacy = await browser.get("/account/privacy")
    requested = await browser.post(
        "/account/privacy",
        data={"kind": "delete", "csrf": _csrf(privacy.text), "confirm": who.email},
    )
    assert requested.status_code in (302, 303), requested.text[:400]
    listed = (await core.http.get(f"{V1}/me/dsr", headers=_bearer(access))).json()["items"]
    first = next(r for r in listed if r["kind"] == "delete")
    assert first["status"] == "scheduled"
    waited = datetime.fromisoformat(first["erase_after"]) - datetime.fromisoformat(
        first["created_at"]
    )
    assert waited == timedelta(hours=core.rt.settings.dsr_erase_after_hours)
    same = await core.http.post(
        f"{V1}/me/dsr", json={"kind": "delete"}, headers=_idem(_bearer(access))
    )
    assert same.status_code == 202, same.text
    assert same.json()["dsr_id"] == first["id"]
    await core.deliver_mail()
    mails = await core.mailpit.texts_to(who.email)
    assert any("scheduled for deletion" in (m.get("Subject") or "") for m in mails)
    page = await browser.get("/account/privacy")
    assert f"/account/privacy/{first['id']}/cancel" in page.text
    cancelled = await browser.post(
        f"/account/privacy/{first['id']}/cancel", data={"csrf": _csrf(page.text)}
    )
    assert cancelled.status_code in (302, 303), cancelled.text[:400]
    again = await core.http.post(f"{V1}/me/dsr/{first['id']}/cancel", headers=_bearer(access))
    assert again.status_code == 409, again.text
    second = await core.http.post(
        f"{V1}/me/dsr", json={"kind": "delete"}, headers=_idem(_bearer(access))
    )
    assert second.status_code == 202, second.text
    dsr_id = second.json()["dsr_id"]
    assert dsr_id != first["id"]
    assert second.json()["status"] == "scheduled"
    statuses = {r.id: r.status for r in await _rows(core, DsrRequest, DsrRequest.user_id == uid)}
    assert statuses[first["id"]] == "cancelled"
    assert await _count(core, Message, Message.recipient_hash.in_(hashes)) >= 2  # code, notice

    # nothing happens before the window ends
    assert await erasure.erase_due(core.rt) == 0
    assert (await core.http.get("/oauth/userinfo", headers=_bearer(access))).status_code == 200

    # the window ends: the scheduler's job erases the account
    later = datetime.now(UTC) + timedelta(hours=core.rt.settings.dsr_erase_after_hours, minutes=5)
    assert await erasure.erase_due(core.rt, now=later) == 1

    user = (await _rows(core, User, User.id == uid))[0]
    assert user.erased_at is not None
    assert user.disabled_at is not None
    assert user.email == f"{uid}@erased.invalid"
    assert (user.name, user.phone, user.password_hash, user.profile) == ("", None, None, {})
    assert user.default_resume_file_id is None
    assert user.email_verified_at is None
    for model, where in (
        (BrowserSession, BrowserSession.user_id == uid),
        (RefreshToken, RefreshToken.user_id == uid),
        (AuthCode, AuthCode.user_id == uid),
        (OAuthConsent, OAuthConsent.user_id == uid),
        (FederatedIdentity, FederatedIdentity.user_id == uid),
        (OneTimeCode, or_(OneTimeCode.user_id == uid, OneTimeCode.destination_hash.in_(hashes))),
        (Membership, Membership.user_id == uid),
        (Relation, Relation.subject == uid),
        (NetworkProfile, NetworkProfile.user_id == uid),
        (Availability, Availability.user_id == uid),
        (NotificationPreference, NotificationPreference.user_id == uid),
        (Notification, Notification.user_id == uid),
        (MarketApplication, MarketApplication.user_id == uid),
        (Handoff, Handoff.user_id == uid),
        (MemoryItem, MemoryItem.user_id == uid),
        (StoredFile, StoredFile.owner_user_id == uid),
        (StoredFile, StoredFile.id.in_([f.id for f in own_files])),
        (Invitation, func.lower(Invitation.email) == who.email.lower()),
    ):
        assert await _count(core, model, where) == 0, model.__name__
    assert not any(blob_exists(minio, key) for key in keys)
    kept = (await _rows(core, StoredFile, StoredFile.id == org_file_id))[0]
    assert kept.owner_user_id is None
    assert blob_exists(minio, org_file.storage_key)
    grants = await _rows(core, Grant, Grant.user_id == uid)
    assert grants
    assert all(g.revoked_at is not None for g in grants)
    event = (await _rows(core, CalendarEvent, CalendarEvent.id == event_id))[0]
    assert event.organizer_user_id is None
    assert event.attendee_user_ids == [partner.user_id]
    for message in await _rows(core, Message, Message.recipient_hash.in_(hashes)):
        assert (message.recipient, message.recipient_name, message.body) == (None, None, "")
        assert message.status not in ("queued", "retrying")
    assert (await core.http.get(f"/calendar/feeds/{feed}.ics")).status_code == 404
    requests = {r.id: r for r in await _rows(core, DsrRequest, DsrRequest.user_id == uid)}
    assert requests[dsr_id].status == "open"
    assert requests[dsr_id].expected_products
    assert requests[export.json()["dsr_id"]].status == "cancelled"
    assert requests[first["id"]].subject == {"user_id": uid}
    assert await _count(core, Membership, Membership.org_id == org) == 1  # the partner owns it
    erased = await _rows(core, AuditEvent, AuditEvent.action == "user.erased")
    assert [a.subject for a in erased] == [uid]
    trail = json.dumps([erased[0].meta, erased[0].actor], ensure_ascii=False)
    assert who.email not in trail
    assert who.name not in trail
    assert phone[3:] not in trail

    # every credential is dead
    for path in ("/oauth/userinfo", f"{V1}/me"):
        assert (await core.http.get(path, headers=_bearer(access))).status_code == 401, path
    assert await _introspect(core, "kadr-web", access) == {"active": False}
    assert await _introspect(core, "kadr", access) == {"active": False}
    assert await _introspect(core, "kadr-web", refresh, "refresh_token") == {"active": False}
    refreshed = await core.http.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": refresh},
        auth=("kadr-web", "kadr-web-dev-secret"),
    )
    assert refreshed.status_code == 400
    assert refreshed.json()["error"] == "invalid_grant"
    signed_out = await browser.get("/account")
    assert signed_out.status_code in (302, 303)
    assert signed_out.headers["location"].startswith("/signin")
    assert await _count(core, OAuthConsent, OAuthConsent.client_id == app_client) == 0

    # products hear it on Kafka
    while await outbox.relay_once(core.rt.sessionmaker, core.rt.publisher):
        pass
    deleted = await kafka_event(redpanda, "core.user", "core.user.deleted", {"user_id": uid})
    assert set(deleted["data"]) == {"user_id", "org_ids", "requested_at", "erased_at"}
    assert deleted["data"]["org_ids"] == [org]
    assert datetime.fromisoformat(deleted["data"]["erased_at"]) == later
    asked_products = await kafka_event(
        redpanda, "core.dsr", "core.dsr.requested", {"dsr_id": dsr_id}
    )
    assert asked_products["data"]["kind"] == "delete"
    assert who.email in asked_products["data"]["subject"]["emails"]
    assert phone in asked_products["data"]["subject"]["phones"]
    left = await kafka_event(redpanda, "core.member", "core.member.removed", {"user_id": uid})
    assert left["data"] == {"org_id": org, "user_id": uid, "reason": "erased"}

    # products answer; the person is told at the address kept for it, which then goes too
    await answer_dsr(core, dsr_id, requests[dsr_id].expected_products)
    done = (await _rows(core, DsrRequest, DsrRequest.id == dsr_id))[0]
    assert done.status == "completed"
    assert done.subject == {"user_id": uid}
    await core.deliver_mail()
    mails = await core.mailpit.texts_to(who.email)
    assert any((m.get("Subject") or "") == "Your data was deleted" for m in mails)
    last = await _rows(core, Message, Message.recipient_hash == contact_hash(who.email))
    assert all(m.recipient is None for m in last)

    # a second run changes nothing
    published = await _count(core, OutboxEvent)
    assert await erasure.erase_due(core.rt, now=later) == 0
    assert await _count(core, OutboxEvent) == published
    assert await _count(core, AuditEvent, AuditEvent.action == "user.erased") == 1
    async with core.rt.sessionmaker() as session:
        again_done = await session.get(DsrRequest, dsr_id)
        assert again_done is not None
        assert again_done.status == "completed"
    await browser.aclose()
    await partner.browser.aclose()


async def test_an_only_owner_closes_their_org_before_asking_to_be_erased(core: Core) -> None:
    owner = await sign_up(core, "Solo Owner")
    org = await new_org(core, owner, f"Solo {secrets.token_hex(2)}")
    token = _bearer(owner.token)
    refused = await core.http.post(f"{V1}/me/dsr", json={"kind": "delete"}, headers=_idem(token))
    assert refused.status_code == 409, refused.text
    assert [o["id"] for o in refused.json()["orgs"]] == [org]

    page = await owner.browser.get(f"/orgs/{org}")
    assert f"/orgs/{org}/close" in page.text
    wrong = await owner.browser.post(
        f"/orgs/{org}/close", data={"csrf": _csrf(page.text), "confirm": "not the name"}
    )
    assert wrong.status_code == 422, wrong.text[:300]
    closed = await core.http.post(f"{V1}/orgs/{org}/close", headers=owner.auth(org))
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert (await core.http.get(f"{V1}/orgs/{org}", headers=owner.auth(org))).status_code == 404
    events = await _rows(core, OutboxEvent, OutboxEvent.key == org)
    assert "core.org.closed" in [e.payload["type"] for e in events]

    asked = await core.http.post(f"{V1}/me/dsr", json={"kind": "delete"}, headers=_idem(token))
    assert asked.status_code == 202, asked.text
    assert asked.json()["status"] == "scheduled"
    kept = await core.http.post(f"{V1}/me/dsr/{asked.json()['dsr_id']}/cancel", headers=token)
    assert kept.status_code == 200, kept.text
    assert kept.json()["status"] == "cancelled"
    assert (await core.http.get(f"{V1}/me", headers=token)).status_code == 200
    await owner.browser.aclose()
