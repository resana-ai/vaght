import asyncio
import email.utils
import re
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import Any

import structlog
from aiosmtpd.smtp import SMTP, Envelope, Session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import contact_hash
from resana_core.errors import ProblemError
from resana_core.kit.ids import new_id
from resana_core.kit.text import normalize_email
from resana_core.models import Enrollment, InboundAddress, InboundEmail, Message
from resana_core.runtime import Runtime
from resana_core.services import comms, files, replies

log = structlog.get_logger(__name__)

_QUOTE_MARKERS = re.compile(
    r"^(On .+ wrote:|در تاریخ .+ نوشت:|-----Original Message-----|From: .+|________________)$",
    re.MULTILINE,
)
RESUME_TYPES = ("application/pdf", files.DOCX, "text/plain", "image/png", "image/jpeg")


def _text_of(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    content = part.get_content()
    if part.get_content_type() == "text/html":
        content = re.sub(r"<(br|/p|/div)[^>]*>", "\n", content, flags=re.IGNORECASE)
        content = re.sub(r"<[^>]+>", "", content)
    return str(content)


def strip_quoted(text: str) -> str:
    text = text.replace("\r\n", "\n")
    match = _QUOTE_MARKERS.search(text)
    body = text[: match.start()] if match else text
    lines = [line for line in body.splitlines() if not line.lstrip().startswith(">")]
    return "\n".join(lines).strip()


def _attachments(message: EmailMessage) -> list[tuple[str, str, bytes]]:
    out: list[tuple[str, str, bytes]] = []
    for part in message.iter_attachments():
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        name = part.get_filename() or "attachment"
        out.append((name, part.get_content_type(), payload))
    return out


class InboundHandler:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt
        self.domain = rt.settings.inbound_domain.lower()

    async def handle_RCPT(
        self,
        server: SMTP,
        session: Session,
        envelope: Envelope,
        address: str,
        rcpt_options: list[str],
    ) -> str:
        local, _, domain = address.lower().partition("@")
        if domain != self.domain:
            return "550 5.1.1 not a mailbox of this domain"
        if not await self._known(local):
            return "550 5.1.1 unknown mailbox"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def _known(self, local: str) -> bool:
        async with self.rt.sessionmaker() as session:
            if local[:2] in ("r-", "b-", "u-"):
                found = await session.scalar(
                    select(Message.id).where(Message.reply_token == local[2:])
                )
                return found is not None
            address = await session.get(InboundAddress, local)
            return address is not None and address.disabled_at is None

    async def handle_DATA(self, server: SMTP, session: Session, envelope: Envelope) -> str:
        raw = envelope.original_content or envelope.content
        if not isinstance(raw, bytes):
            raw = str(raw).encode()
        if len(raw) > self.rt.settings.inbound_max_bytes:
            return "552 5.3.4 message too large"
        message = BytesParser(policy=policy.default).parsebytes(raw)
        if not isinstance(message, EmailMessage):
            return "554 5.6.0 malformed message"
        try:
            for rcpt in envelope.rcpt_tos:
                await self.deliver(
                    rcpt.lower().partition("@")[0], message, str(envelope.mail_from or "")
                )
        except Exception:
            log.exception("inbound.failed")
            return "451 4.3.0 temporary failure, try again later"
        return "250 Message accepted for delivery"

    async def deliver(self, local: str, message: EmailMessage, mail_from: str) -> None:
        async with self.rt.sessionmaker() as session, session.begin():
            header_id = str(message.get("Message-ID") or "") or None
            if header_id and await session.scalar(
                select(InboundEmail.id).where(
                    InboundEmail.message_id_header == f"{local}:{header_id}"
                )
            ):
                return
            kind = {"r-": "reply", "b-": "bounce", "u-": "unsubscribe"}.get(local[:2], "mailbox")
            record = InboundEmail(
                id=new_id("inb"),
                kind=kind,
                sender_hash=contact_hash(mail_from or "unknown"),
                subject=str(message.get("Subject") or "")[:500] or None,
                message_id_header=f"{local}:{header_id}" if header_id else None,
                file_ids=[],
                status="received",
                received_at=datetime.now(UTC),
            )
            session.add(record)
            if kind == "mailbox":
                await self._mailbox(session, record, local, message)
            else:
                await self._token(session, record, kind, local[2:], message)

    async def _token(
        self,
        session: AsyncSession,
        record: InboundEmail,
        kind: str,
        token: str,
        message: EmailMessage,
    ) -> None:
        original = await session.scalar(select(Message).where(Message.reply_token == token))
        if original is None:
            record.status = "unmatched"
            return
        record.org_id, record.product = original.org_id, original.product
        if kind == "reply":
            await replies.record_reply(
                session,
                original,
                text=strip_quoted(_text_of(message)),
                channel="email",
                subject=str(message.get("Subject") or ""),
            )
        elif kind == "bounce":
            original.status = "failed"
            original.error = "bounced: " + strip_quoted(_text_of(message))[:500]
            if original.enrollment_id:
                enrollment = await session.get(Enrollment, original.enrollment_id)
                if enrollment is not None and enrollment.status == "active":
                    enrollment.status = "stopped"
                    enrollment.stopped_reason = "bounced"
            await outbox.emit(
                session,
                "core.message.failed",
                key=original.id,
                org_id=original.org_id,
                data={
                    **comms.refs(original),
                    "status": "bounced",
                    "reason": "bounced",
                    "bounce": "hard",
                },
            )
        else:
            hashes = [original.recipient_hash]
            if original.headers.get(comms.INTERNAL_HASH):
                hashes.append(original.headers[comms.INTERNAL_HASH])
            if original.org_id:
                await comms.suppress(
                    session,
                    org_id=original.org_id,
                    channel="email",
                    hashes=hashes,
                    reason="unsubscribe",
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
                        "recipient_hash": value,
                        "contact_hash": value,
                        "product": original.product,
                        "channel": "email",
                        "source": "list_unsubscribe",
                        **comms.unsubscribed_refs(original),
                    },
                )
        record.status = "processed"

    async def _mailbox(
        self, session: AsyncSession, record: InboundEmail, local: str, message: EmailMessage
    ) -> None:
        address = await session.get(InboundAddress, local)
        if address is None:
            record.status = "unmatched"
            return
        record.org_id, record.product = address.org_id, address.product
        sender_name, sender = email.utils.parseaddr(
            str(message.get("Reply-To") or message.get("From") or "")
        )
        stored: list[dict[str, Any]] = []
        for name, content_type, payload in _attachments(message)[:5]:
            sniffed = files.sniff(payload, content_type)
            if sniffed not in RESUME_TYPES or len(payload) > self.rt.settings.max_upload_bytes:
                continue
            try:
                saved = await files.store_bytes(
                    session,
                    self.rt,
                    org_id=address.org_id,
                    product=address.product,
                    name=name,
                    content_type=sniffed,
                    data=payload,
                )
            except ProblemError:
                continue
            stored.append(
                {"file_id": saved.id, "file_name": saved.name, "content_type": saved.content_type}
            )
        record.file_ids = [s["file_id"] for s in stored]
        primary = stored[0] if stored else {}
        await outbox.emit(
            session,
            "core.message.inbound_email",
            key=record.id,
            org_id=address.org_id,
            data={
                "message_id": record.id,
                "ref": address.ref,
                "product": address.product,
                "from": normalize_email(sender) or sender,
                "from_name": sender_name or None,
                "subject": str(message.get("Subject") or "")[:300],
                "body": strip_quoted(_text_of(message))[:10000],
                "file_id": primary.get("file_id"),
                "file_name": primary.get("file_name"),
                "content_type": primary.get("content_type"),
                "attachments": stored,
            },
        )
        record.status = "processed"


async def serve(rt: Runtime, stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    handler = InboundHandler(rt)
    server = await loop.create_server(
        lambda: SMTP(
            handler,
            hostname=rt.settings.inbound_domain,
            data_size_limit=rt.settings.inbound_max_bytes,
            enable_SMTPUTF8=True,
        ),
        host=rt.settings.inbound_smtp_host,
        port=rt.settings.inbound_smtp_port,
    )
    log.info(
        "inbound.listening", port=rt.settings.inbound_smtp_port, domain=rt.settings.inbound_domain
    )
    try:
        await stop.wait()
    finally:
        server.close()
        await server.wait_closed()
