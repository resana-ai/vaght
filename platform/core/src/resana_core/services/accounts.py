import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import outbox
from resana_core.crypto import contact_hash, numeric_code, random_token, token_hash
from resana_core.errors import ProblemError, invalid
from resana_core.i18n import Translator
from resana_core.kit.ids import new_id
from resana_core.kit.text import normalize_email, normalize_phone, to_ascii_digits
from resana_core.models import (
    BrowserSession,
    Grant,
    Membership,
    OAuthClient,
    OAuthConsent,
    OneTimeCode,
    OrgProduct,
    RefreshToken,
    User,
)
from resana_core.passwords import hash_password, needs_rehash, verify_password, weakness
from resana_core.runtime import Runtime
from resana_core.services import comms
from resana_core.templating import EmailContent

MAX_CODE_ATTEMPTS = 5
LOCK_AFTER = 8
LOCK_MINUTES = 15
AVATAR_COLORS = (
    "#FF9A4D",
    "#7C3AED",
    "#38BDF8",
    "#FF5C47",
    "#22C55E",
    "#EAB308",
    "#F472B6",
    "#14B8A6",
)


def avatar_index(user_id: str) -> int:
    return int(hashlib.sha256(user_id.encode()).hexdigest(), 16) % len(AVATAR_COLORS)


def avatar_color(user_id: str) -> str:
    return AVATAR_COLORS[avatar_index(user_id)]


def clean_email(value: str) -> str:
    email = normalize_email(value or "")
    if not email:
        raise invalid("enter a valid email address", field="email")
    return email


async def user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(func.lower(User.email) == email.lower()))


@dataclass(slots=True)
class CodeTicket:
    id: str
    destination: str
    channel: str
    expires_at: datetime


async def issue_code(
    session: AsyncSession,
    rt: Runtime,
    *,
    purpose: str,
    channel: str,
    destination: str,
    locale: str,
    user: User | None = None,
    bind_hash: str | None = None,
    product: str | None = None,
    ttl_minutes: int | None = None,
) -> CodeTicket:
    now = datetime.now(UTC)
    address = comms.destination(channel, destination)
    digest = contact_hash(address)
    allowed, retry = await rt.limiter.hit(
        f"code:{purpose}:{digest}",
        limit=rt.settings.otp_per_destination,
        window_seconds=rt.settings.otp_window_seconds,
    )
    if not allowed:
        raise ProblemError(429, "rate_limited", "too many codes requested", retry_after=retry)
    await session.execute(
        update(OneTimeCode)
        .where(
            OneTimeCode.destination_hash == digest,
            OneTimeCode.purpose == purpose,
            OneTimeCode.used_at.is_(None),
        )
        .values(used_at=now)
    )
    code = numeric_code(6)
    ticket = OneTimeCode(
        id=new_id("ocd"),
        purpose=purpose,
        destination_hash=digest,
        channel=channel,
        code_hash=token_hash(f"{purpose}:{digest}:{code}"),
        bind_hash=bind_hash,
        user_id=user.id if user else None,
        product=product,
        created_at=now,
        expires_at=now + timedelta(minutes=ttl_minutes or rt.settings.login_code_ttl_minutes),
    )
    session.add(ticket)
    t = Translator(locale)
    brand = rt.settings.brand_name_fa if t.locale == "fa" else rt.settings.brand_name_en
    minutes = ttl_minutes or rt.settings.login_code_ttl_minutes
    key = purpose if t.has(f"email.code.{purpose}.subject") else "generic"
    if channel == "email":
        await comms.send_platform_email(
            session,
            rt,
            to=address,
            name=user.name if user else None,
            locale=t.locale,
            content=EmailContent(
                subject=t(f"email.code.{key}.subject", brand=brand, code=code),
                heading=t(f"email.code.{key}.heading", brand=brand),
                paragraphs=[t(f"email.code.{key}.body", minutes=minutes, brand=brand)],
                code=code,
                footnote=t("email.code.footnote"),
            ),
        )
    else:
        if rt.sms is None:
            raise ProblemError(503, "sms_unavailable", "SMS delivery is not configured")
        await comms.enqueue(
            session,
            product="core",
            channel="sms",
            to=address,
            body=t("sms.code", code=code, brand=brand, minutes=minutes),
            locale=t.locale,
        )
    await session.flush()
    return CodeTicket(ticket.id, address, channel, ticket.expires_at)


async def check_code(
    session: AsyncSession,
    *,
    purpose: str,
    destination: str,
    code: str,
    ticket_id: str | None = None,
) -> OneTimeCode:
    digest = contact_hash(destination)
    query = select(OneTimeCode).where(
        OneTimeCode.purpose == purpose,
        OneTimeCode.destination_hash == digest,
        OneTimeCode.used_at.is_(None),
    )
    if ticket_id:
        query = query.where(OneTimeCode.id == ticket_id)
    ticket = await session.scalar(
        query.order_by(OneTimeCode.created_at.desc()).limit(1).with_for_update()
    )
    now = datetime.now(UTC)
    if ticket is None or ticket.expires_at < now:
        raise ProblemError(410, "code_expired", "this code has expired; request a new one")
    if ticket.attempts >= MAX_CODE_ATTEMPTS:
        raise ProblemError(429, "too_many_attempts", "too many wrong attempts; request a new code")
    ticket.attempts += 1
    entered = to_ascii_digits(code or "").strip().replace(" ", "")
    if token_hash(f"{purpose}:{digest}:{entered}") != ticket.code_hash:
        await session.flush()
        raise ProblemError(
            400,
            "code_invalid",
            "the code is not correct",
            attempts_left=MAX_CODE_ATTEMPTS - ticket.attempts,
        )
    ticket.used_at = now
    return ticket


async def ticket_exists(session: AsyncSession, *, otp_id: str, product: str | None) -> bool:
    ticket = await session.get(OneTimeCode, otp_id)
    return ticket is not None and ticket.product == product


async def known_to_product(session: AsyncSession, user_id: str, product: str) -> bool:
    """Whether a product may see a person's contact details: they signed in to it, granted it
    access, or belong to an organization that installed it."""
    if not product:
        return False
    clients = select(OAuthClient.id).where(OAuthClient.product == product)
    for query in (
        select(OAuthConsent.user_id).where(
            OAuthConsent.user_id == user_id, OAuthConsent.client_id.in_(clients)
        ),
        select(RefreshToken.id).where(
            RefreshToken.user_id == user_id, RefreshToken.client_id.in_(clients)
        ),
        select(Grant.id).where(
            Grant.user_id == user_id, Grant.product == product, Grant.revoked_at.is_(None)
        ),
        select(Membership.org_id)
        .join(OrgProduct, OrgProduct.org_id == Membership.org_id)
        .where(Membership.user_id == user_id, OrgProduct.product == product),
    ):
        if await session.scalar(query.limit(1)) is not None:
            return True
    return False


async def verify_ticket(
    session: AsyncSession, *, otp_id: str, code: str, product: str | None
) -> tuple[OneTimeCode | None, int]:
    ticket = await session.get(OneTimeCode, otp_id, with_for_update=True)
    now = datetime.now(UTC)
    if (
        ticket is None
        or ticket.product != product
        or ticket.used_at is not None
        or ticket.expires_at < now
    ):
        raise ProblemError(410, "code_expired", "this code has expired; request a new one")
    if ticket.attempts >= MAX_CODE_ATTEMPTS:
        raise ProblemError(429, "too_many_attempts", "too many wrong attempts; request a new code")
    ticket.attempts += 1
    entered = to_ascii_digits(code or "").strip().replace(" ", "")
    if token_hash(f"{ticket.purpose}:{ticket.destination_hash}:{entered}") != ticket.code_hash:
        return None, MAX_CODE_ATTEMPTS - ticket.attempts
    ticket.used_at = now
    return ticket, MAX_CODE_ATTEMPTS - ticket.attempts


async def register(
    session: AsyncSession,
    rt: Runtime,
    *,
    name: str,
    email: str,
    password: str | None,
    locale: str,
) -> tuple[User | None, CodeTicket]:
    address = clean_email(email)
    display = " ".join(name.split())[:160]
    if len(display) < 2:
        raise invalid("enter your name", field="name")
    if password is not None:
        problem = weakness(password, email=address, name=display)
        if problem:
            raise invalid("choose a stronger password", field="password", reason=problem)
    existing = await user_by_email(session, address)
    if existing is not None:
        if existing.email_verified_at is None and existing.disabled_at is None:
            existing.name = display
            existing.locale = locale
            if password is not None:
                existing.password_hash = hash_password(password)
            ticket = await issue_code(
                session,
                rt,
                purpose="verify",
                channel="email",
                destination=address,
                locale=locale,
                user=existing,
            )
            return existing, ticket
        t = Translator(locale)
        brand = rt.settings.brand_name_fa if t.locale == "fa" else rt.settings.brand_name_en
        await comms.send_platform_email(
            session,
            rt,
            to=address,
            locale=existing.locale,
            name=existing.name,
            content=EmailContent(
                subject=t("email.exists.subject", brand=brand),
                heading=t("email.exists.heading"),
                paragraphs=[t("email.exists.body", brand=brand)],
                button=(
                    t("email.exists.button"),
                    f"{rt.settings.public_url}/signin?email={address}",
                ),
            ),
        )
        return None, CodeTicket("", address, "email", datetime.now(UTC) + timedelta(minutes=10))
    user = User(
        id=new_id("usr"),
        email=address,
        name=display,
        password_hash=hash_password(password) if password else None,
        locale=locale,
        is_staff=address in {e.lower() for e in rt.settings.staff_emails},
        profile={},
    )
    session.add(user)
    await session.flush()
    ticket = await issue_code(
        session,
        rt,
        purpose="verify",
        channel="email",
        destination=address,
        locale=locale,
        user=user,
    )
    return user, ticket


async def confirm_email(session: AsyncSession, *, email: str, code: str) -> User:
    address = clean_email(email)
    await check_code(session, purpose="verify", destination=address, code=code)
    user = await user_by_email(session, address)
    if user is None:
        raise ProblemError(404, "not_found", "account not found")
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
        await outbox.emit(session, "core.user.created", key=user.id, data={"user_id": user.id})
    return user


async def password_login(
    session: AsyncSession, rt: Runtime, *, email: str, password: str, ip: str
) -> User:
    address = normalize_email(email or "") or ""
    allowed, retry = await rt.limiter.hit(
        f"login:{ip}", limit=rt.settings.ratelimit_login_per_minute * 3, window_seconds=60
    )
    if not allowed:
        raise ProblemError(429, "rate_limited", "too many attempts", retry_after=retry)
    user = await user_by_email(session, address) if address else None
    now = datetime.now(UTC)
    if user is not None and user.locked_until and user.locked_until > now:
        raise ProblemError(423, "locked", "too many failed attempts; try again later or use a code")
    if user is None or not verify_password(user.password_hash, password):
        if user is not None:
            user.failed_logins += 1
            if user.failed_logins >= LOCK_AFTER:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                user.failed_logins = 0
        raise ProblemError(401, "invalid_credentials", "email or password is not correct")
    if user.disabled_at is not None:
        raise ProblemError(403, "account_disabled", "this account is disabled")
    if user.email_verified_at is None:
        raise ProblemError(403, "email_unverified", "verify your email first")
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.failed_logins = 0
    user.locked_until = None
    return user


async def code_login_start(
    session: AsyncSession, rt: Runtime, *, email: str, locale: str
) -> CodeTicket:
    address = clean_email(email)
    user = await user_by_email(session, address)
    if user is None or user.disabled_at is not None:
        return CodeTicket("", address, "email", datetime.now(UTC) + timedelta(minutes=10))
    return await issue_code(
        session,
        rt,
        purpose="login",
        channel="email",
        destination=address,
        locale=user.locale or locale,
        user=user,
    )


async def code_login_finish(session: AsyncSession, *, email: str, code: str) -> User:
    address = clean_email(email)
    await check_code(session, purpose="login", destination=address, code=code)
    user = await user_by_email(session, address)
    if user is None or user.disabled_at is not None:
        raise ProblemError(401, "invalid_credentials", "account not available")
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
        await outbox.emit(session, "core.user.created", key=user.id, data={"user_id": user.id})
    user.failed_logins = 0
    user.locked_until = None
    return user


async def reset_start(session: AsyncSession, rt: Runtime, *, email: str, locale: str) -> CodeTicket:
    address = clean_email(email)
    user = await user_by_email(session, address)
    if user is None or user.disabled_at is not None:
        return CodeTicket("", address, "email", datetime.now(UTC) + timedelta(minutes=10))
    return await issue_code(
        session,
        rt,
        purpose="reset",
        channel="email",
        destination=address,
        locale=user.locale or locale,
        user=user,
    )


async def reset_finish(session: AsyncSession, *, email: str, code: str, password: str) -> User:
    address = clean_email(email)
    user = await user_by_email(session, address)
    if user is None:
        raise ProblemError(410, "code_expired", "this code has expired; request a new one")
    problem = weakness(password, email=address, name=user.name)
    if problem:
        raise invalid("choose a stronger password", field="password", reason=problem)
    await check_code(session, purpose="reset", destination=address, code=code)
    user.password_hash = hash_password(password)
    user.failed_logins = 0
    user.locked_until = None
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
    await revoke_all_sessions(session, user.id)
    return user


async def change_password(
    session: AsyncSession, user: User, *, current: str | None, new: str, keep_session: str
) -> None:
    if user.password_hash and not verify_password(user.password_hash, current or ""):
        raise ProblemError(401, "invalid_credentials", "your current password is not correct")
    problem = weakness(new, email=user.email, name=user.name)
    if problem:
        raise invalid("choose a stronger password", field="password", reason=problem)
    user.password_hash = hash_password(new)
    await revoke_all_sessions(session, user.id, except_id=keep_session)


async def start_session(
    session: AsyncSession,
    rt: Runtime,
    user: User,
    *,
    method: str,
    ip: str | None,
    user_agent: str | None,
) -> tuple[str, BrowserSession]:
    token = random_token(32)
    now = datetime.now(UTC)
    row = BrowserSession(
        id=new_id("ses"),
        token_hash=token_hash(token),
        user_id=user.id,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=rt.settings.session_days),
        ip=ip,
        user_agent=(user_agent or "")[:400],
        auth_method=method,
    )
    session.add(row)
    user.last_login_at = now
    await session.flush()
    return token, row


async def session_user(
    session: AsyncSession, token: str | None
) -> tuple[BrowserSession, User] | None:
    if not token:
        return None
    row = await session.scalar(
        select(BrowserSession).where(BrowserSession.token_hash == token_hash(token))
    )
    now = datetime.now(UTC)
    if row is None or row.revoked_at is not None or row.expires_at < now:
        return None
    user = await session.get(User, row.user_id)
    if user is None or user.disabled_at is not None:
        return None
    if (now - row.last_seen_at).total_seconds() > 300:
        row.last_seen_at = now
    return row, user


async def revoke_session(session: AsyncSession, session_id: str, *, user_id: str) -> None:
    now = datetime.now(UTC)
    await session.execute(
        update(BrowserSession)
        .where(BrowserSession.id == session_id, BrowserSession.user_id == user_id)
        .values(revoked_at=now)
    )
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id == session_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def revoke_all_sessions(
    session: AsyncSession, user_id: str, *, except_id: str | None = None
) -> None:
    now = datetime.now(UTC)
    query = update(BrowserSession).where(
        BrowserSession.user_id == user_id, BrowserSession.revoked_at.is_(None)
    )
    if except_id:
        query = query.where(BrowserSession.id != except_id)
    await session.execute(query.values(revoked_at=now))
    tokens = update(RefreshToken).where(
        RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
    )
    if except_id:
        tokens = tokens.where(
            (RefreshToken.session_id.is_(None)) | (RefreshToken.session_id != except_id)
        )
    await session.execute(tokens.values(revoked_at=now))


PHONE_PURPOSE = "phone"


async def phone_start(
    session: AsyncSession, rt: Runtime, user: User, *, phone: str, locale: str | None = None
) -> CodeTicket:
    """Send a code by SMS to a mobile number the person wants on their account."""
    normalized = normalize_phone(phone or "")
    if not normalized:
        raise invalid("enter a valid mobile number", field="phone")
    if rt.sms is None:
        raise ProblemError(503, "sms_unavailable", "SMS delivery is not configured")
    profile = dict(user.profile or {})
    profile["pending_phone"] = normalized
    user.profile = profile
    return await issue_code(
        session,
        rt,
        purpose=PHONE_PURPOSE,
        channel="sms",
        destination=normalized,
        locale=locale or user.locale,
        user=user,
    )


async def phone_finish(session: AsyncSession, user: User, *, code: str) -> User:
    """Verify the code and put the number on the account; a number nobody verified moves over."""
    pending = str((user.profile or {}).get("pending_phone") or "")
    if not pending:
        raise ProblemError(409, "no_pending_phone", "request a code for a mobile number first")
    await check_code(session, purpose=PHONE_PURPOSE, destination=pending, code=code)
    holder = await session.scalar(
        select(User).where(User.phone == pending, User.id != user.id).with_for_update()
    )
    if holder is not None:
        if holder.phone_verified_at is not None:
            raise ProblemError(
                409, "phone_taken", "this mobile number is verified on another account"
            )
        holder.phone = None
        await session.flush()
    profile = dict(user.profile or {})
    profile.pop("pending_phone", None)
    user.profile = profile
    user.phone = pending
    user.phone_verified_at = datetime.now(UTC)
    await session.flush()
    await outbox.emit(
        session,
        "core.user.updated",
        key=user.id,
        data={"user_id": user.id, "changed": ["phone"]},
    )
    return user


async def update_profile(
    session: AsyncSession,
    user: User,
    *,
    name: str | None = None,
    locale: str | None = None,
    timezone: str | None = None,
    phone: str | None = None,
) -> None:
    if name is not None:
        cleaned = " ".join(name.split())[:160]
        if len(cleaned) < 2:
            raise invalid("enter your name", field="name")
        user.name = cleaned
    if locale in ("fa", "en"):
        user.locale = locale
    if timezone:
        user.timezone = timezone[:40]
    if phone is not None:
        normalized = normalize_phone(phone) if phone else None
        if phone and not normalized:
            raise invalid("enter a valid mobile number", field="phone")
        if normalized != user.phone:
            user.phone = normalized
            user.phone_verified_at = None
