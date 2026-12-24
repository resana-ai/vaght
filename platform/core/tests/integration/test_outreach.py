"""Ahanroba's outreach and the talent network on the running Core: sequences sent through the
real worker functions into Mailpit, replies over Core's own inbound SMTP server, Kavenegar's
callback, suppressions, talent search with consented contact, skills and audit batches."""

import asyncio
import secrets
import smtplib
from collections.abc import AsyncIterator
from email.message import EmailMessage
from typing import Any

import pytest
from harness import SMS_CALLBACK_SECRET, Core, new_org, service, sign_up
from sqlalchemy import select

from resana_core.crypto import contact_hash
from resana_core.models import Message, OutboxEvent
from resana_core.services import comms, outreach
from resana_core.workers import inbound

pytestmark = pytest.mark.integration

V1 = "/platform/v1"
ALWAYS = {"hours": "00:00-23:59", "closed_weekdays": [], "skip_holidays": False}


@pytest.fixture(scope="module")
async def inbound_smtp(core: Core) -> AsyncIterator[tuple[str, int]]:
    """Core's inbound SMTP server (the ``inbound`` worker role) on its configured port."""
    stop = asyncio.Event()
    task = asyncio.create_task(inbound.serve(core.rt, stop))
    for _ in range(100):
        try:
            _, writer = await asyncio.open_connection(
                core.rt.settings.inbound_smtp_host, core.rt.settings.inbound_smtp_port
            )
            writer.close()
            break
        except OSError:
            await asyncio.sleep(0.05)
    yield core.rt.settings.inbound_smtp_host, core.rt.settings.inbound_smtp_port
    stop.set()
    await task


async def _sequence(
    core: Core,
    headers: dict[str, str],
    enrollments: list[dict[str, Any]],
    steps: list[dict[str, Any]],
) -> dict[str, Any]:
    made = await core.http.post(
        f"{V1}/sequences",
        json={
            "ref": f"campaign-{secrets.token_hex(3)}",
            "sender": {"display_name": "Ahanroba Talent", "daily_cap": 100},
            "send_window": ALWAYS,
            "steps": steps,
            "enrollments": enrollments,
        },
        headers={**headers, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert made.status_code == 201, made.text
    return dict(made.json())


async def _send_due(core: Core) -> None:
    await outreach.tick(core.rt)
    await core.deliver_mail()


async def test_sequence_email_reply_stops_the_enrollment(
    core: Core, inbound_smtp: tuple[str, int]
) -> None:
    owner = await sign_up(core, "Talent Lead")
    org = await new_org(core, owner, "Ahanroba Agency")
    ahanroba = await service(core, "ahanroba-api", org)
    candidate = f"candidate.{secrets.token_hex(3)}@resana.test"
    sequence = await _sequence(
        core,
        ahanroba,
        [{"ref": "cand-1", "to": {"email": candidate}, "variables": {"name": "Sara"}}],
        [
            {"channel": "email", "subject": "Hello {{ name }}", "body": "Hi {{ name }}, a role?"},
            {
                "channel": "email",
                "subject": "Following up",
                "body": "Any thoughts?",
                "delay_days": 2,
            },
        ],
    )
    enrollment_id = sequence["enrollments"][0]["enrollment_id"]
    await _send_due(core)
    caught = await core.mailpit.texts_to(candidate)
    assert caught, "the first step was not sent"
    first = caught[0]
    assert first["Subject"] == "Hello Sara"
    reply_to = first["ReplyTo"][0]["Address"]
    assert reply_to.startswith("r-")

    mail = EmailMessage()
    mail["From"] = candidate
    mail["To"] = reply_to
    mail["Subject"] = "Re: Hello Sara"
    mail["Message-ID"] = f"<{secrets.token_hex(6)}@resana.test>"
    mail.set_content("Yes, I am interested.\n\nOn Monday Ahanroba wrote:\n> Hi Sara")
    host, port = inbound_smtp
    await asyncio.to_thread(_smtp_send, host, port, candidate, reply_to, mail)

    view = (
        await core.http.get(f"{V1}/sequences/{sequence['sequence_id']}", headers=ahanroba)
    ).json()
    assert view["enrollments"][0]["status"] == "replied"
    async with core.rt.sessionmaker() as session:
        reply = await session.scalar(
            select(Message).where(
                Message.enrollment_id == enrollment_id, Message.direction == "inbound"
            )
        )
    assert reply is not None
    detail = (await core.http.get(f"{V1}/messages/{reply.id}", headers=ahanroba)).json()
    assert detail["text"] == "Yes, I am interested."
    assert detail["direction"] == "inbound"

    resumed = await core.http.post(
        f"{V1}/sequences/{sequence['sequence_id']}/enrollments/{enrollment_id}/resume",
        json={"not_before": "2026-01-01T00:00:00+00:00"},
        headers=ahanroba,
    )
    assert resumed.json()["status"] == "active"
    stopped = await core.http.post(
        f"{V1}/sequences/{sequence['sequence_id']}/enrollments/{enrollment_id}/stop",
        json={"reason": "hired elsewhere"},
        headers=ahanroba,
    )
    assert stopped.json()["status"] == "stopped"
    cancelled = await core.http.patch(
        f"{V1}/sequences/{sequence['sequence_id']}", json={"status": "cancelled"}, headers=ahanroba
    )
    assert cancelled.json()["status"] == "cancelled"


def _smtp_send(host: str, port: int, sender: str, to: str, mail: EmailMessage) -> None:
    with smtplib.SMTP(host, port, timeout=10) as client:
        client.send_message(mail, from_addr=sender, to_addrs=[to])


async def test_sms_stop_word_and_carrier_reports(core: Core) -> None:
    owner = await sign_up(core, "Sms Lead")
    org = await new_org(core, owner, "Sms Agency")
    ahanroba = await service(core, "ahanroba-api", org)
    phone = f"0912{secrets.randbelow(10**7):07d}"
    sequence = await _sequence(
        core,
        ahanroba,
        [{"ref": "cand-sms", "to": {"phone": phone}}],
        [
            {"channel": "sms", "body": "A role for you. Reply 11 to stop."},
            {"channel": "sms", "body": "Still interested?", "delay_days": 0},
        ],
    )
    await _send_due(core)
    gateway = f"98{phone[1:]}@{core.rt.settings.sms_smtp_domain}"
    assert any(
        "A role for you" in (m.get("Text") or "") for m in await core.mailpit.texts_to(gateway)
    )

    refused = await core.http.post(
        "/webhooks/sms/kavenegar", params={"secret": "wrong"}, data={"from": phone, "message": "11"}
    )
    assert refused.status_code == 403
    stop = await core.http.post(
        "/webhooks/sms/kavenegar",
        params={"secret": SMS_CALLBACK_SECRET},
        data={"from": f"+98{phone[1:]}", "message": "۱۱"},
    )
    assert stop.status_code == 200, stop.text
    assert stop.json()["message_id"]
    view = (
        await core.http.get(f"{V1}/sequences/{sequence['sequence_id']}", headers=ahanroba)
    ).json()
    assert view["enrollments"][0]["status"] == "stopped"
    assert view["enrollments"][0]["stopped_reason"] == "suppressed"

    # The product learns who opted out from the message they answered, not from the hash.
    async with core.rt.sessionmaker() as session:
        sent_ids = set(
            (
                await session.scalars(
                    select(Message.id).where(Message.sequence_id == sequence["sequence_id"])
                )
            ).all()
        )
        events = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.key == contact_hash(f"+98{phone[1:]}"))
            )
        ).all()
    unsubscribed = [
        e.payload["data"] for e in events if e.payload["type"] == "core.contact.unsubscribed"
    ]
    assert len(unsubscribed) == 1, unsubscribed
    assert unsubscribed[0]["message_id"] in sent_ids
    assert unsubscribed[0]["enrollment_ref"] == "cand-sms"
    assert unsubscribed[0]["sequence_id"] == sequence["sequence_id"]
    assert unsubscribed[0]["source"] == "sms_keyword"

    blocked = await core.http.post(
        f"{V1}/messages",
        json={
            "channel": "sms",
            "to": phone,
            "body": "one more",
            "transactional": False,
            "kind": "outreach",
        },
        headers={**ahanroba, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert blocked.status_code == 202, blocked.text
    await core.deliver_mail()
    status = (await core.http.get(f"{V1}/messages/{blocked.json()['id']}", headers=ahanroba)).json()
    assert status["status"] in ("suppressed", "failed")

    async with core.rt.sessionmaker() as session:
        sent = await session.scalar(
            select(Message).where(
                Message.sequence_id == sequence["sequence_id"], Message.provider_ref.is_not(None)
            )
        )
    assert sent is not None
    report = await core.http.post(
        "/webhooks/sms/kavenegar",
        params={"secret": SMS_CALLBACK_SECRET},
        data={"messageid": sent.provider_ref, "status": "11"},
    )
    assert report.status_code == 200, report.text
    failed = (await core.http.get(f"{V1}/messages/{sent.id}", headers=ahanroba)).json()
    assert failed["status"] == "failed"
    assert failed["error"] == "carrier_11"


async def test_suppressions_skills_and_audit_batches(core: Core) -> None:
    owner = await sign_up(core, "Audit Lead")
    org = await new_org(core, owner, "Audit Agency")
    ahanroba = await service(core, "ahanroba-api", org)
    email = f"quiet.{secrets.token_hex(3)}@resana.test"
    suppressed = await core.http.post(
        f"{V1}/suppressions",
        json={
            "org_id": org,
            "channel": "email",
            "contact_hash": contact_hash(email),
            "reason": "asked",
        },
        headers=ahanroba,
    )
    assert suppressed.status_code == 201, suppressed.text
    assert suppressed.json()["suppressed"] == ["email"]
    sent = await core.http.post(
        f"{V1}/messages",
        json={
            "channel": "email",
            "to": email,
            "subject": "Hi",
            "body": "Hello",
            "kind": "outreach",
        },
        headers={**ahanroba, "Idempotency-Key": secrets.token_hex(8)},
    )
    await core.deliver_mail()
    assert not await core.mailpit.texts_to(email, wait=False)
    detail = (await core.http.get(f"{V1}/messages/{sent.json()['id']}", headers=ahanroba)).json()
    assert detail["status"] in ("suppressed", "failed")

    skills = await core.http.post(
        f"{V1}/skills/normalize",
        json={"skills": ["Python", "پایتون", "basket weaving"]},
        headers=ahanroba,
    )
    items = skills.json()["items"]
    assert items[0]["key"] == items[1]["key"]
    assert items[0]["known"] is True
    assert items[2]["known"] is False

    batch = await core.http.post(
        f"{V1}/audit",
        json={
            "events": [
                {"actor_id": owner.user_id, "action": "campaign.launched", "target": "camp-1"},
                {"action": "candidate.exported", "meta": {"count": 3}},
            ]
        },
        headers=ahanroba,
    )
    assert batch.status_code == 202, batch.text
    assert batch.json()["accepted"] == 2
    trail = (
        await core.http.get(
            f"{V1}/audit/events", params={"product": "ahanroba"}, headers=owner.auth(org)
        )
    ).json()
    assert {"campaign.launched", "candidate.exported"} <= {e["action"] for e in trail["items"]}


async def test_talent_search_and_consented_contact(core: Core) -> None:
    talent = await sign_up(core, "Open Talent")
    profile = await core.http.put(
        f"{V1}/me/network-profile",
        json={
            "headline": "Senior backend developer",
            "city": "Tehran",
            "experience_years": 7,
            "skills": ["Python", "PostgreSQL"],
            "visible_fields": ["headline", "city", "skills", "experience_years"],
            "discoverable": True,
        },
        headers=talent.auth(),
    )
    assert profile.status_code == 200, profile.text
    profile_id = profile.json()["id"]

    recruiter = await sign_up(core, "Network Recruiter")
    org = await new_org(core, recruiter, "Hiring Studio")
    ahanroba = await service(core, "ahanroba-api", org)
    found = await core.http.get(
        f"{V1}/search/talent", params={"skills": "python", "city": "Tehran"}, headers=ahanroba
    )
    assert found.status_code == 200, found.text
    hit = next(i for i in found.json()["items"] if i["id"] == profile_id)
    assert "name" not in hit
    assert "email" not in hit

    asked = await core.http.post(
        f"{V1}/messages",
        json={
            "channel": "resana_chat",
            "to": {"profile_id": profile_id},
            "body": "We have a backend role you might like.",
            "ref": "talent-1",
        },
        headers={**ahanroba, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert asked.status_code == 202, asked.text
    request_id = asked.json()["request_id"]
    await core.deliver_mail()
    assert await core.mailpit.texts_to(talent.email)

    mine = (await core.http.get(f"{V1}/me/contact-requests", headers=talent.auth())).json()
    assert request_id in {r["id"] for r in mine["items"]}
    accepted = await core.http.post(
        f"{V1}/me/contact-requests/{request_id}/decision",
        json={"decision": "accept"},
        headers=talent.auth(),
    )
    assert accepted.json()["status"] == "accepted"
    seen = (await core.http.get(f"{V1}/profiles/{profile_id}", headers=ahanroba)).json()
    assert seen["granted"] is True
    assert seen["email"] == talent.email

    revoked = await core.http.post(
        f"{V1}/me/contact-requests/{request_id}/decision",
        json={"decision": "revoke"},
        headers=talent.auth(),
    )
    assert revoked.json()["status"] == "revoked"
    hidden = (await core.http.get(f"{V1}/profiles/{profile_id}", headers=ahanroba)).json()
    assert "email" not in hidden

    gone = await core.http.delete(f"{V1}/me/network-profile", headers=talent.auth())
    assert gone.status_code == 204
    assert (await core.http.get(f"{V1}/profiles/{profile_id}", headers=ahanroba)).status_code == 404


async def test_a_step_whose_key_names_another_message_is_not_sent(core: Core) -> None:
    """A sequence step's message key (``seq:<enrollment>:<step>``) already names another message:
    the step is refused, not answered with that message, and the sequence goes on."""
    owner = await sign_up(core, "Keyed Talent Lead")
    org = await new_org(core, owner, f"Keyed Agency {secrets.token_hex(3)}")
    ahanroba = await service(core, "ahanroba-api", org)
    candidate = f"candidate.{secrets.token_hex(3)}@resana.test"
    sequence = await _sequence(
        core,
        ahanroba,
        [{"ref": "cand-keyed", "to": {"email": candidate}, "variables": {"name": "Sara"}}],
        [{"channel": "email", "subject": "Hello {{ name }}", "body": "Hi {{ name }}, a role?"}],
    )
    enrollment_id = sequence["enrollments"][0]["enrollment_id"]
    key = f"seq:{enrollment_id}:1"
    async with core.rt.sessionmaker() as session, session.begin():
        await comms.enqueue(
            session,
            product="ahanroba",
            channel="email",
            to=f"someone.else.{secrets.token_hex(3)}@resana.test",
            subject="Something else",
            body="Not the step",
            org_id=org,
            idempotency_key=key,
        )
    await outreach.tick(core.rt)
    async with core.rt.sessionmaker() as session:
        steps = await session.scalars(select(Message).where(Message.enrollment_id == enrollment_id))
        assert steps.all() == []
        (keyed,) = await session.scalars(select(Message).where(Message.idempotency_key == key))
        assert keyed.body == "Not the step"
    view = (
        await core.http.get(f"{V1}/sequences/{sequence['sequence_id']}", headers=ahanroba)
    ).json()
    assert view["enrollments"][0]["status"] == "completed"
