import asyncio
import fnmatch
import hashlib
import hmac
import ipaddress
import json
import socket
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit
from resana_core.crypto import random_token, seal, unseal
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.kit.events import CloudEvent
from resana_core.kit.ids import new_id
from resana_core.models import Product, WebhookDelivery, WebhookSubscription
from resana_core.runtime import Runtime

log = structlog.get_logger(__name__)

BACKOFF = (60, 300, 900, 3600, 10800, 21600, 43200)
DISABLE_AFTER = 50


async def _public_address(host: str, allow_private: bool) -> None:
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror as exc:
        raise ProblemError(422, "webhook_unresolvable", f"cannot resolve {host}") from exc
    if allow_private:
        return
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ProblemError(
                422, "webhook_private_address", "webhook URLs must point to a public address"
            )


async def validate_url(rt: Runtime, url: str) -> str:
    parts = urlsplit(url.strip())
    allow_private = rt.settings.webhook_allow_private
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise invalid("the webhook URL must be an absolute https URL", field="url")
    if parts.scheme == "http" and not allow_private:
        raise invalid("webhook URLs must use https", field="url")
    if parts.username or parts.password:
        raise invalid("credentials in the URL are not allowed", field="url")
    await _public_address(parts.hostname, allow_private)
    return url.strip()


async def _allowed_events(session: AsyncSession, product: str) -> list[str]:
    row = await session.get(Product, product)
    return list(row.webhook_events) if row else []


def view(sub: WebhookSubscription, *, secret: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": sub.id,
        "org_id": sub.org_id,
        "product": sub.product,
        "url": sub.url,
        "events": list(sub.events),
        "status": sub.status,
        "description": sub.description,
        "active": sub.status == "active",
        "created_at": sub.created_at.isoformat() if sub.created_at else None,
        "disabled_reason": sub.disabled_reason,
    }
    if secret:
        out["secret"] = secret
    return out


async def update(
    session: AsyncSession,
    rt: Runtime,
    sub: WebhookSubscription,
    *,
    actor: dict[str, str],
    url: str | None = None,
    events: list[str] | None = None,
    description: str | None = None,
    active: bool | None = None,
) -> WebhookSubscription:
    """PATCH: change the URL, the events, the description, or pause and resume."""
    if url is not None:
        sub.url = await validate_url(rt, url)
    if events is not None:
        allowed = await _allowed_events(session, sub.product)
        wanted = [e for e in dict.fromkeys(events) if e]
        if not wanted:
            raise invalid("choose at least one event", field="events")
        unknown = [e for e in wanted if not any(fnmatch.fnmatch(a, e) for a in allowed)]
        if unknown:
            raise invalid("unknown events", field="events", unknown=unknown, allowed=allowed)
        sub.events = wanted
    if description is not None:
        sub.description = description.strip()[:200] or None
    if active is not None:
        sub.status = "active" if active else "paused"
        if active:
            sub.consecutive_failures = 0
            sub.disabled_reason = None
    await audit.record(
        session,
        org_id=sub.org_id,
        product=sub.product,
        actor=actor,
        action="webhook.updated",
        subject=sub.id,
    )
    await session.flush()
    return sub


async def create(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    product: str,
    url: str,
    events: list[str],
    actor: dict[str, str],
    description: str | None = None,
) -> tuple[WebhookSubscription, str]:
    clean = await validate_url(rt, url)
    allowed = await _allowed_events(session, product)
    wanted = [e for e in dict.fromkeys(events) if e]
    if not wanted:
        raise invalid("choose at least one event", field="events")
    unknown = [e for e in wanted if not any(fnmatch.fnmatch(a, e) for a in allowed)]
    if unknown:
        raise invalid("unknown events", field="events", unknown=unknown, allowed=allowed)
    secret = f"whsec_{random_token(24)}"
    sub = WebhookSubscription(
        id=new_id("whs"),
        org_id=org_id,
        product=product,
        url=clean,
        events=wanted,
        secret_sealed="",
        status="active",
        description=(description or "").strip()[:200] or None,
        created_by=actor.get("id"),
    )
    sub.secret_sealed = seal(secret, purpose="webhook", context=sub.id)
    session.add(sub)
    await session.flush()
    await audit.record(
        session,
        org_id=org_id,
        product=product,
        actor=actor,
        action="webhook.created",
        subject=sub.id,
    )
    return sub, secret


async def get(session: AsyncSession, org_id: str, sub_id: str) -> WebhookSubscription:
    sub = await session.get(WebhookSubscription, sub_id)
    if sub is None or sub.org_id != org_id or sub.status == "deleted":
        raise not_found("webhook subscription")
    return sub


async def rotate(session: AsyncSession, sub: WebhookSubscription, actor: dict[str, str]) -> str:
    secret = f"whsec_{random_token(24)}"
    sub.secret_sealed = seal(secret, purpose="webhook", context=sub.id)
    await audit.record(
        session,
        org_id=sub.org_id,
        product=sub.product,
        actor=actor,
        action="webhook.secret_rotated",
        subject=sub.id,
    )
    return secret


def signature(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


async def _post(rt: Runtime, sub: WebhookSubscription, delivery: WebhookDelivery) -> None:
    body = json.dumps(delivery.payload, ensure_ascii=False, separators=(",", ":")).encode()
    secret = unseal(sub.secret_sealed, purpose="webhook", context=sub.id)
    timestamp = int(time.time())
    started = time.monotonic()
    delivery.attempts += 1
    try:
        host = urlsplit(sub.url).hostname or ""
        await _public_address(host, rt.settings.webhook_allow_private)
        res = await rt.http.post(
            sub.url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Resana-Webhooks/1",
                "Resana-Signature": signature(secret, timestamp, body),
                "Resana-Event": delivery.event_type,
                "Resana-Delivery": delivery.id,
                "Resana-Timestamp": str(timestamp),
            },
            timeout=rt.settings.webhook_timeout_seconds,
            follow_redirects=False,
        )
        delivery.response_status = res.status_code
        delivery.response_excerpt = res.text[:500]
        ok = 200 <= res.status_code < 300
        delivery.error = None if ok else f"HTTP {res.status_code}"
    except (httpx.HTTPError, ProblemError) as exc:
        ok = False
        delivery.response_status = None
        delivery.error = str(exc)[:500] or exc.__class__.__name__
    delivery.duration_ms = int((time.monotonic() - started) * 1000)
    now = datetime.now(UTC)
    if ok:
        delivery.status = "succeeded"
        delivery.delivered_at = now
        delivery.next_attempt_at = None
        sub.consecutive_failures = 0
        return
    sub.consecutive_failures += 1
    age = now - delivery.created_at
    if (
        delivery.event_type.endswith(".test")
        or delivery.attempts > len(BACKOFF)
        or age > timedelta(hours=rt.settings.webhook_max_age_hours)
    ):
        delivery.status = "failed"
        delivery.next_attempt_at = None
    else:
        delivery.status = "retrying"
        delivery.next_attempt_at = now + timedelta(seconds=BACKOFF[delivery.attempts - 1])
    if sub.consecutive_failures >= DISABLE_AFTER and sub.status == "active":
        sub.status = "disabled"
        sub.disabled_reason = "too many consecutive failures"


async def send_test(
    session: AsyncSession, rt: Runtime, sub: WebhookSubscription
) -> WebhookDelivery:
    event = CloudEvent(
        source="resana/core",
        type=f"{sub.product}.webhook.test",
        subject=sub.id,
        tenantid=sub.org_id,
        data={"subscription_id": sub.id, "message": "This is a test delivery from Resana."},
    )
    delivery = WebhookDelivery(
        id=new_id("whd"),
        subscription_id=sub.id,
        event_id=event.id,
        event_type=event.type,
        payload=event.model_dump(mode="json", exclude_none=True),
        status="pending",
        attempts=0,
        created_at=datetime.now(UTC),
    )
    session.add(delivery)
    await _post(rt, sub, delivery)
    await session.flush()
    return delivery


OUTCOMES = {"succeeded": "delivered", "failed": "failed"}


def delivery_view(delivery: WebhookDelivery) -> dict[str, Any]:
    return {
        "id": delivery.id,
        "event": delivery.event_type,
        "event_type": delivery.event_type,
        "event_id": delivery.event_id,
        "status": delivery.response_status,
        "http_status": delivery.response_status,
        "outcome": OUTCOMES.get(delivery.status, "retrying"),
        "attempts": delivery.attempts,
        "duration_ms": delivery.duration_ms,
        "error": delivery.error,
        "at": (delivery.delivered_at or delivery.created_at).isoformat(),
        "next_attempt_at": delivery.next_attempt_at.isoformat()
        if delivery.next_attempt_at
        else None,
    }


async def deliveries(
    session: AsyncSession, sub: WebhookSubscription, limit: int = 50
) -> list[WebhookDelivery]:
    return list(
        (
            await session.scalars(
                select(WebhookDelivery)
                .where(WebhookDelivery.subscription_id == sub.id)
                .order_by(WebhookDelivery.created_at.desc())
                .limit(limit)
            )
        ).all()
    )


async def route(session: AsyncSession, event: CloudEvent) -> int:
    if not event.tenantid:
        return 0
    product = event.type.split(".", 1)[0]
    subs = (
        await session.scalars(
            select(WebhookSubscription).where(
                WebhookSubscription.org_id == event.tenantid,
                WebhookSubscription.product == product,
                WebhookSubscription.status == "active",
            )
        )
    ).all()
    created = 0
    now = datetime.now(UTC)
    payload = event.model_dump(mode="json", exclude_none=True)
    for sub in subs:
        if not any(fnmatch.fnmatch(event.type, pattern) for pattern in sub.events):
            continue
        session.add(
            WebhookDelivery(
                id=new_id("whd"),
                subscription_id=sub.id,
                event_id=event.id,
                event_type=event.type,
                payload=payload,
                status="pending",
                attempts=0,
                created_at=now,
                next_attempt_at=now,
            )
        )
        created += 1
    return created


async def dispatch_due(rt: Runtime, *, limit: int = 20) -> int:
    now = datetime.now(UTC)
    async with rt.sessionmaker() as session, session.begin():
        due = (
            await session.scalars(
                select(WebhookDelivery)
                .where(
                    WebhookDelivery.status.in_(("pending", "retrying")),
                    WebhookDelivery.next_attempt_at <= now,
                )
                .order_by(WebhookDelivery.next_attempt_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for delivery in due:
            sub = await session.get(WebhookSubscription, delivery.subscription_id)
            if sub is None or sub.status != "active":
                delivery.status = "failed"
                delivery.error = "subscription is not active"
                continue
            await _post(rt, sub, delivery)
        return len(due)
