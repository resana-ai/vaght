import email.utils
from dataclasses import dataclass, field
from email.message import EmailMessage

import aiosmtplib

from resana_core.settings import Settings


@dataclass(slots=True)
class Attachment:
    filename: str
    content_type: str
    data: bytes
    inline_method: str | None = None


@dataclass(slots=True)
class OutgoingMail:
    to: str
    subject: str
    text: str
    html: str | None = None
    to_name: str | None = None
    from_name: str | None = None
    reply_to: str | None = None
    envelope_from: str | None = None
    message_id: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    attachments: list[Attachment] = field(default_factory=list)


class MailError(Exception):
    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def configured(self) -> bool:
        return bool(self._settings.smtp_host)

    def build(self, mail: OutgoingMail) -> EmailMessage:
        msg = EmailMessage()
        sender_name, sender = email.utils.parseaddr(self._settings.mail_from)
        msg["From"] = email.utils.formataddr((mail.from_name or sender_name, sender))
        msg["To"] = email.utils.formataddr((mail.to_name or "", mail.to))
        msg["Subject"] = mail.subject
        msg["Date"] = email.utils.formatdate(localtime=False)
        msg["Message-ID"] = mail.message_id or email.utils.make_msgid(
            domain=self._settings.inbound_domain
        )
        if mail.reply_to:
            msg["Reply-To"] = mail.reply_to
        for name, value in mail.headers.items():
            msg[name] = value
        msg.set_content(mail.text)
        if mail.html:
            msg.add_alternative(mail.html, subtype="html")
        for item in mail.attachments:
            maintype, _, subtype = item.content_type.partition("/")
            params = {"method": item.inline_method} if item.inline_method else {}
            msg.add_attachment(
                item.data, maintype=maintype, subtype=subtype, filename=item.filename, params=params
            )
        return msg

    async def send(self, mail: OutgoingMail) -> str:
        if not self._settings.smtp_host:
            raise MailError("SMTP is not configured", permanent=False)
        message = self.build(mail)
        password = self._settings.smtp_password
        try:
            errors, response = await aiosmtplib.send(
                message,
                sender=mail.envelope_from,
                recipients=[mail.to],
                hostname=self._settings.smtp_host,
                port=self._settings.smtp_port,
                username=self._settings.smtp_username,
                password=password.get_secret_value() if password else None,
                start_tls=self._settings.smtp_starttls and not self._settings.smtp_tls,
                use_tls=self._settings.smtp_tls,
                timeout=20,
            )
        except aiosmtplib.SMTPRecipientsRefused as exc:
            raise MailError(str(exc), permanent=True) from exc
        except aiosmtplib.SMTPResponseException as exc:
            raise MailError(f"{exc.code} {exc.message}", permanent=500 <= exc.code < 600) from exc
        except (aiosmtplib.SMTPException, OSError, TimeoutError) as exc:
            raise MailError(str(exc), permanent=False) from exc
        if errors:
            code, text = next(iter(errors.values()))
            raise MailError(f"{code} {text}", permanent=500 <= code < 600)
        return str(message["Message-ID"]) + " " + response
