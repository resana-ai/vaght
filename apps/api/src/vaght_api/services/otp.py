"""A guest's phone confirmation (spec §3 "تأیید موبایل با OTP").

A five-digit code from Core's OTP service, valid two minutes, three attempts. Limits: 3 sends per
15 minutes and 10 per day per number, 50 per day per host (never charged to the host's SMS
allowance). A foreign number, or a host over the daily cap, gets the code by e-mail instead.
"""

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.errors import Problem
from vaght_api.ids import new_id
from vaght_api.models.booking import OtpChallenge
from vaght_api.platform import Platform
from vaght_api.services.common import phone_key
from vaght_api.settings import Settings
from vaght_common.phone import is_iranian_mobile, mask_phone, normalize_phone

TTL = timedelta(minutes=2)
MAX_ATTEMPTS = 3
PER_PHONE_WINDOW = (3, timedelta(minutes=15))
PER_PHONE_DAY = 10


async def send(
    session: AsyncSession,
    platform: Platform,
    settings: Settings,
    *,
    tenant_id: str,
    host_id: str,
    phone: str,
    email: str | None,
) -> dict[str, str]:
    e164 = normalize_phone(phone)
    if e164 is None:
        raise Problem(422, "validation-error", "Invalid phone number")
    now = clock.now()
    key = phone_key(tenant_id, e164)
    recent = await session.scalar(
        select(func.count())
        .select_from(OtpChallenge)
        .where(OtpChallenge.phone_key == key, OtpChallenge.created_at > now - PER_PHONE_WINDOW[1])
    )
    today = await session.scalar(
        select(func.count())
        .select_from(OtpChallenge)
        .where(OtpChallenge.phone_key == key, OtpChallenge.created_at > now - timedelta(days=1))
    )
    if (recent or 0) >= PER_PHONE_WINDOW[0] or (today or 0) >= PER_PHONE_DAY:
        raise Problem(429, "otp-rate-limited", "Too many code requests", retry_after=900)
    host_today = await session.scalar(
        select(func.count())
        .select_from(OtpChallenge)
        .where(OtpChallenge.host_id == host_id, OtpChallenge.created_at > now - timedelta(days=1))
    )
    by_sms = is_iranian_mobile(e164) and (host_today or 0) < settings.sms_otp_daily_per_host
    destination = e164 if by_sms else (email or "")
    if not destination:
        raise Problem(422, "validation-error", "An e-mail address is needed to receive the code")
    challenge = await platform.send_otp(
        destination=destination, purpose="vaght.guest_phone", binding=key
    )
    row = OtpChallenge(
        id=new_id("otp"),
        tenant_id=tenant_id,
        host_id=host_id,
        phone_key=key,
        core_otp_id=challenge.id,
        channel="sms" if by_sms else "email",
        destination_masked=mask_phone(e164) if by_sms else challenge.destination_masked,
        expires_at=now + TTL,
        created_at=now,
    )
    session.add(row)
    return {
        "otp_id": row.id,
        "channel": row.channel,
        "destination": row.destination_masked,
        "expires_at": row.expires_at.isoformat(),
    }


async def verify(session: AsyncSession, platform: Platform, *, otp_id: str, code: str) -> str:
    row = await session.get(OtpChallenge, otp_id, with_for_update=True)
    now = clock.now()
    if row is None or row.expires_at < now or row.verified_at or row.attempts >= MAX_ATTEMPTS:
        raise Problem(422, "otp-invalid", "Invalid or expired code")
    row.attempts += 1
    if not row.core_otp_id or not await platform.verify_otp(
        otp_id=row.core_otp_id, code=code.strip()
    ):
        raise Problem(422, "otp-invalid", "Invalid or expired code")
    row.verified_at = now
    return row.id


async def consume(
    session: AsyncSession, *, otp_token: str, tenant_id: str, host_id: str, phone: str
) -> None:
    """The booking accepts a verified, unused code for this number and this host, once."""
    row = await session.get(OtpChallenge, otp_token, with_for_update=True)
    e164 = normalize_phone(phone)
    if (
        row is None
        or e164 is None
        or row.verified_at is None
        or row.used_at is not None
        or row.phone_key != phone_key(tenant_id, e164)
        or row.host_id != host_id
        or clock.now() - row.verified_at > timedelta(minutes=30)
    ):
        raise Problem(422, "otp-invalid", "Invalid or expired code")
    row.used_at = clock.now()
