"""How a product's notification reaches a person over e-mail, SMS and messengers, and what the
product hears when it does not.

Mail goes to Mailpit over real SMTP; a mail server refusing a recipient is Mailpit's own SMTP
server answering 550 (its Chaos triggers, ``Mailpit.refusing``). SMS goes through the e-mail
gateway, so Mailpit refuses those too.
"""

import json
import secrets
from typing import Any

import httpx
from harness import Core, new_org, service, sign_up
from sqlalchemy import select

from resana_core.models import Message, OutboxEvent

V1 = "/platform/v1"


async def _events(core: Core, kind: str, message_ids: list[str]) -> list[dict[str, Any]]:
    async with core.rt.sessionmaker() as session:
        found = await session.scalars(
            select(OutboxEvent).where(OutboxEvent.key.in_(message_ids)).order_by(OutboxEvent.id)
        )
        return [e.payload["data"] for e in found.all() if e.payload["type"] == kind]


async def test_a_product_email_notice_is_the_product_message(core: Core) -> None:
    """notify's e-mail went out as Core's own, so a product never heard that it failed."""
    person = await sign_up(core, "Mailed Member")
    org = await new_org(core, person, f"Mailed {secrets.token_hex(3)}")
    pazira = await service(core, "pazira-api", org)

    async def notify(title: str) -> str:
        sent = await core.http.post(
            f"{V1}/notifications",
            json={
                "recipient": {"user_id": person.user_id},
                "data": {"title": title},
                "channels": ["email"],
                "kind": "contract_ready",
            },
            headers={**pazira, "Idempotency-Key": secrets.token_hex(8)},
        )
        assert sent.status_code == 202, sent.text
        (delivery,) = sent.json()["deliveries"]
        return str(delivery["id"])

    delivered = await notify("Your contract is ready")
    await core.deliver_mail()
    async with core.rt.sessionmaker() as session:
        message = await session.get(Message, delivered)
        assert message is not None
        assert message.product == "pazira"
        assert message.kind == "contract_ready"
        assert message.status == "delivered"
    (mail,) = [
        m
        for m in await core.mailpit.texts_to(person.email)
        if m["Subject"] == "Your contract is ready"
    ]
    async with httpx.AsyncClient(base_url=core.mailpit.api) as http:
        headers = (await http.get(f"/api/v1/message/{mail['ID']}/headers")).json()
    assert headers["X-Resana-Product"] == ["pazira"]
    (event,) = await _events(core, "core.message.delivered", [delivered])
    assert event["product"] == "pazira"
    assert event["channel"] == "email"

    refused = await notify("Your contract is ready again")
    async with core.mailpit.refusing():
        await core.deliver_mail()
    (failed,) = await _events(core, "core.message.failed", [refused])
    assert failed["product"] == "pazira"
    assert failed["channel"] == "email"
    assert failed["kind"] == "contract_ready"
    assert failed["reason"] == "permanent"


async def _notify(core: Core, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    sent = await core.http.post(
        f"{V1}/notifications",
        json=body,
        headers={**headers, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert sent.status_code == 202, sent.text
    answer: dict[str, Any] = sent.json()
    return answer


async def _messages(core: Core, notification_id: str) -> dict[str, Message]:
    async with core.rt.sessionmaker() as session:
        found = await session.scalars(
            select(Message).where(Message.notification_id == notification_id)
        )
        return {m.channel: m for m in found.all()}


async def test_a_failed_channel_hands_over_to_the_next(core: Core) -> None:
    person = await sign_up(core, "Failover Member")
    org = await new_org(core, person, f"Failover {secrets.token_hex(3)}")
    pazira = await service(core, "pazira-api", org)
    phone = f"0912{secrets.randbelow(10**7):07d}"
    sent = await _notify(
        core,
        pazira,
        {
            "recipient": {"user_id": person.user_id, "phone": phone},
            "data": {"title": "Sign your contract", "text": "It is ready to sign."},
            "channels": ["in_app", "sms", "email"],
            "failover": True,
            "kind": "contract_ready",
        },
    )
    notification_id = sent["notification_id"]
    assert [(d["channel"], d["status"]) for d in sent["deliveries"]] == [
        ("in_app", "accepted"),
        ("sms", "accepted"),
        ("email", "standby"),
    ]
    async with core.mailpit.refusing():
        await core.deliver_mail()  # the SMS gateway refuses the text
    chain = await _messages(core, notification_id)
    sms, email = chain["sms"], chain["email"]
    assert (sms.channel, sms.status, sms.failure_reason) == ("sms", "failed", "permanent")
    assert (email.channel, email.status) == ("email", "queued")
    await core.deliver_mail()  # the e-mail goes out
    delivered = (await _messages(core, notification_id))["email"]
    assert delivered.status == "delivered"
    assert not await _events(core, "core.message.failed", [sms.id, delivered.id])
    (event,) = await _events(core, "core.message.delivered", [delivered.id])
    assert event["notification_id"] == notification_id
    assert event["recipient_ref"] == f"user:{person.user_id}"

    # a channel that reaches the person stands the later ones down
    first_ok = await _notify(
        core,
        pazira,
        {
            "recipient": {"user_id": person.user_id, "phone": phone},
            "data": {"title": "Welcome"},
            "channels": ["email", "sms"],
            "failover": True,
        },
    )
    await core.deliver_mail()
    chain = await _messages(core, first_ok["notification_id"])
    assert (chain["email"].status, chain["sms"].status) == ("delivered", "skipped")
    assert chain["sms"].recipient is None


async def test_the_product_hears_once_every_channel_failed(core: Core) -> None:
    person = await sign_up(core, "Unreachable Member")
    org = await new_org(core, person, f"Unreachable {secrets.token_hex(3)}")
    pazira = await service(core, "pazira-api", org)
    phone = f"0912{secrets.randbelow(10**7):07d}"
    sent = await _notify(
        core,
        pazira,
        {
            "recipient": {"user_id": person.user_id, "phone": phone},
            "data": {"title": "Your probation review"},
            "channels": ["email", "sms"],
            "failover": True,
            "kind": "probation_review",
        },
    )
    async with core.mailpit.refusing():
        await core.deliver_mail()  # the e-mail bounces; the SMS is released
        await core.deliver_mail()  # the SMS bounces too
    chain = await _messages(core, sent["notification_id"])
    ids = [chain["email"].id, chain["sms"].id]
    (failed,) = await _events(core, "core.message.failed", ids)
    assert failed["message_id"] == chain["sms"].id
    assert failed["notification_id"] == sent["notification_id"]
    assert failed["recipient_ref"] == f"user:{person.user_id}"
    assert failed["reason"] == "permanent"
    assert failed["attempts"] == [
        {"message_id": chain["email"].id, "channel": "email", "reason": "permanent"},
        {"message_id": chain["sms"].id, "channel": "sms", "reason": "permanent"},
    ]
    printed = json.dumps(failed)
    assert phone[1:] not in printed
    assert person.email not in printed

    # without failover each channel reports for itself, naming the person by reference only
    someone = await _notify(
        core,
        pazira,
        {
            "recipient": {"phone": phone, "ref": "employee:pazira:emp_7"},
            "data": {"title": "Your first day"},
            "channels": ["sms"],
        },
    )
    async with core.mailpit.refusing():
        await core.deliver_mail()
    sms = (await _messages(core, someone["notification_id"]))["sms"]
    (own,) = await _events(core, "core.message.failed", [sms.id])
    assert own["recipient_ref"] == "employee:pazira:emp_7"
    assert own["notification_id"] == someone["notification_id"]
    assert "attempts" not in own
