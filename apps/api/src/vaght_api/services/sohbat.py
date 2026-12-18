"""The "Sohbat room" meeting place (spec §9 "محصولات دیگر"): when a booking is made at a Sohbat
location, ``POST /v1/integrations/vaght/rooms`` creates the room and returns its link.

Behind ``VAGHT_SOHBAT_ENABLED``. Two seconds per attempt and one retry by default.
A scheduling outage must not discard the booking.
"""

from datetime import UTC
from typing import TYPE_CHECKING

import httpx
import structlog

from vaght_api.platform import Platform
from vaght_api.settings import Settings

if TYPE_CHECKING:
    from vaght_api.models.booking import Booking, EventType
    from vaght_api.models.hosting import Host

log = structlog.get_logger()
SOHBAT_SCOPE = "sohbat.bookings:write"


async def reserve_booking_room(
    settings: Settings, platform: Platform, booking: Booking, event: EventType, host: Host
) -> bool:
    """Send the same request during checkout and background recovery."""
    if (
        booking.location_kind != "sohbat"
        or booking.sohbat_session_id
        or event.tenant_id != booking.tenant_id
        or host.tenant_id != booking.tenant_id
        or event.id != booking.event_type_id
        or not booking.host_ids
        or host.id != booking.host_ids[0]
    ):
        return False
    room = await create_room(
        settings,
        platform,
        tenant_id=booking.tenant_id,
        booking_id=booking.id,
        previous_booking_id=booking.previous_booking_id,
        event_type_id=booking.event_type_id,
        interviewer_id=host.user_id,
        title=event.title,
        start_iso=booking.start_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    )
    if room is None:
        return False
    booking.location_detail = {**(booking.location_detail or {}), "url": room["room_url"]}
    booking.sohbat_session_id = room["id"]
    return True


async def create_room(
    settings: Settings,
    platform: Platform,
    *,
    tenant_id: str,
    booking_id: str,
    title: str,
    start_iso: str,
    event_type_id: str,
    interviewer_id: str,
    previous_booking_id: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str] | None:
    """``{"id", "room_url"}`` or ``None`` when Sohbat is off, unreachable or refuses."""
    if not settings.sohbat_enabled or settings.sohbat_url is None:
        return None
    try:
        token = await platform.service_token(SOHBAT_SCOPE, audience="sohbat")
    except Exception:  # Core cannot issue the token: the room follows later
        log.warning("sohbat_token_failed")
        return None
    url = f"{str(settings.sohbat_url).rstrip('/')}/v1/integrations/vaght/rooms"
    body = {
        "booking_id": booking_id,
        "previous_booking_id": previous_booking_id,
        "event_type_id": event_type_id,
        "interviewer_id": interviewer_id,
        "title": title[:120],
        "scheduled_at": start_iso,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Resana-Org": tenant_id,
        "Idempotency-Key": f"vaght-room-{booking_id}",
    }
    async with httpx.AsyncClient(
        timeout=settings.sohbat_timeout_seconds, transport=transport
    ) as http:
        for attempt in (1, 2):  # one retry
            try:
                response = await http.post(url, json=body, headers=headers)
            except httpx.HTTPError as exc:
                log.warning("sohbat_unreachable", attempt=attempt, error=type(exc).__name__)
                continue
            if response.status_code in (200, 201):
                try:
                    data = response.json()
                except ValueError:
                    return None
                if not isinstance(data, dict):
                    return None
                room = data.get("room_url") or data.get("url")
                room_id = data.get("id")
                if not isinstance(room_id, str) or not room_id or len(room_id) > 60:
                    return None
                if not isinstance(room, str) or not room.startswith(("https://", "http://")):
                    return None
                return {"id": room_id, "room_url": room}
            if response.status_code < 500:
                log.warning("sohbat_refused", status=response.status_code)
                return None
    return None


async def cancel_room(
    settings: Settings,
    platform: Platform,
    *,
    tenant_id: str,
    session_id: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    if not settings.sohbat_enabled or settings.sohbat_url is None or not session_id:
        return False
    try:
        token = await platform.service_token(SOHBAT_SCOPE, audience="sohbat")
        async with httpx.AsyncClient(
            timeout=settings.sohbat_timeout_seconds, transport=transport
        ) as http:
            response = await http.delete(
                f"{str(settings.sohbat_url).rstrip('/')}/v1/integrations/vaght/rooms/{session_id}",
                headers={"Authorization": f"Bearer {token}", "X-Resana-Org": tenant_id},
            )
    except Exception as exc:
        log.warning("sohbat_cancel_failed", error=type(exc).__name__)
        return False
    return response.status_code in (200, 204, 404)
