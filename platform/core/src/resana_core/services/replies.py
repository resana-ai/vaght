"""Replies, opt-outs and carrier reports that come back for messages Core sent.

A reply (an email to the message's Reply-To token or an SMS from the recipient's number) is kept
as an inbound message, stops the outreach enrollment that sent the original when its sequence
says so, and is announced with ``core.message.received``. The event carries identifiers only;
products read the text with ``GET /platform/v1/messages/{id}``.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import contact_hash
from resana_core.kit.ids import new_id
from resana_core.kit.lexicon import fold, to_latin_digits
from resana_core.kit.text import normalize_phone
from resana_core.models import Enrollment, Message, Sequence
from resana_core.services import comms
from resana_core.settings import Settings


async def record_reply(
    session: AsyncSession,
    original: Message,
    *,
    text: str,
    channel: str,
    subject: str | None = None,
) -> Message:
    now = datetime.now(UTC)
    reply = Message(
        id=new_id("msg"),
        org_id=original.org_id,
        product=original.product,
        direction="inbound",
        channel=channel,
        kind="reply",
        ref=original.ref,
        recipient=None,
        recipient_hash=original.recipient_hash,
        subject=(subject or "")[:300] or None,
        body=text[:10000],
        locale=original.locale,
        reply_ref=original.reply_ref,
        reply_token=comms.new_reply_token(),
        transactional=True,
        retain_recipient=False,
        status="received",
        attempts=0,
        next_attempt_at=None,
        created_at=now,
        delivered_at=now,
        headers={},
        buttons=[],
        segments=1,
        sequence_id=original.sequence_id,
        enrollment_id=original.enrollment_id,
        enrollment_ref=original.enrollment_ref,
        step=original.step,
        reply_to_message_id=original.id,
    )
    session.add(reply)
    if original.enrollment_id:
        enrollment = await session.get(Enrollment, original.enrollment_id, with_for_update=True)
        sequence = await session.get(Sequence, original.sequence_id) if enrollment else None
        if enrollment and sequence and sequence.stop_on_reply and enrollment.status == "active":
            enrollment.status = "replied"
    await session.flush()
    await outbox.emit(
        session,
        "core.message.received",
        key=reply.id,
        org_id=reply.org_id,
        data={**comms.refs(reply), "in_reply_to": original.id, "direction": "inbound"},
    )
    return reply


def is_stop_word(settings: Settings, text: str) -> bool:
    def squash(value: str) -> str:
        return fold(to_latin_digits(value)).replace(" ", "").strip()

    return squash(text) in {squash(w) for w in settings.sms_stop_words}


async def inbound_sms(
    session: AsyncSession, settings: Settings, *, sender: str, text: str
) -> Message | None:
    """Match an SMS to the latest message Core sent that number; a stop word opts it out."""
    phone = normalize_phone(sender, settings.reference_region)
    if not phone:
        return None
    digest = contact_hash(phone)
    original = await session.scalar(
        select(Message)
        .where(
            Message.direction == "outbound",
            Message.channel == "sms",
            Message.recipient_hash == digest,
        )
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    if original is None or original.org_id is None:
        return None
    if is_stop_word(settings, text):
        hashes = [digest]
        if original.headers.get(comms.INTERNAL_HASH):
            hashes.append(original.headers[comms.INTERNAL_HASH])
        await comms.suppress(
            session,
            org_id=original.org_id,
            channel="sms",
            hashes=hashes,
            reason="sms_stop",
            product=original.product,
        )
        for value in hashes:
            await outbox.emit(
                session,
                "core.contact.unsubscribed",
                key=value,
                org_id=original.org_id,
                data={
                    "org_id": original.org_id,
                    "product": original.product,
                    "channel": "sms",
                    "contact_hash": value,
                    "recipient_hash": value,
                    "source": "sms_keyword",
                    **comms.unsubscribed_refs(original),
                },
            )
    return await record_reply(session, original, text=text, channel="sms")


async def sms_report(
    session: AsyncSession, settings: Settings, *, provider_ref: str, status: int
) -> Message | None:
    """Apply a carrier delivery report to the SMS it is about."""
    message = await session.scalar(
        select(Message).where(Message.provider_ref == provider_ref, Message.channel == "sms")
    )
    if message is None:
        return None
    if status in settings.sms_failed_statuses and message.status != "failed":
        hard = status in settings.sms_hard_fail_statuses
        message.status = "failed"
        message.error = f"carrier_{status}"
        if hard and message.enrollment_id:
            enrollment = await session.get(Enrollment, message.enrollment_id)
            if enrollment is not None and enrollment.status == "active":
                enrollment.status = "stopped"
                enrollment.stopped_reason = "bounced"
        await outbox.emit(
            session,
            "core.message.failed",
            key=message.id,
            org_id=message.org_id,
            data={
                **comms.refs(message),
                "status": "failed",
                "reason": f"carrier_{status}",
                "bounce": "hard" if hard else "soft",
            },
        )
    elif status in settings.sms_delivered_statuses and message.delivered_at is None:
        message.status = "delivered"
        message.delivered_at = datetime.now(UTC)
    return message
