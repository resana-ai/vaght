"""Reports and exports (spec §3 "گزارش‌ها"): counts of bookings, cancellations, no-shows, lead time,
team load and fairness, reminder delivery. Aggregated views carry no candidate identity; the
guest's contact appears only in an export that the owner of the bookings (or an admin) asks for.
"""

import csv
import io
import json
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api import clock
from vaght_api.domain.statuses import COUNTED, FINAL
from vaght_api.domain.tz import weekday_index, zone
from vaght_api.ids import new_id
from vaght_api.models.booking import Booking, EventType, Guest, Pool, Reminder
from vaght_api.models.hosting import Host
from vaght_api.models.ops import Operation
from vaght_api.platform import Platform
from vaght_api.services import pools
from vaght_api.services.common import unseal
from vaght_common.jalali import to_jalali


def period_key(day: date, group_by: str, cal: str) -> str:
    if group_by == "month":
        if cal == "jalali":
            j = to_jalali(day)
            return f"{j.year}-{j.month:02d}"
        return f"{day.year}-{day.month:02d}"
    if group_by == "week":
        day -= timedelta(days=weekday_index(day))  # weeks start on Saturday
    if cal == "jalali":
        j = to_jalali(day)
        return f"{j.year}-{j.month:02d}-{j.day:02d}"
    return day.isoformat()


async def overview(
    session: AsyncSession,
    *,
    tenant_id: str,
    host_id: str | None,
    start: datetime,
    end: datetime,
    group_by: str = "week",
    cal: str = "jalali",
    tz: str = "Asia/Tehran",
    views: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Bookings in the range by event type and source, and over time (the host's zone and calendar)."""
    stmt = (
        select(Booking, EventType.title)
        .join(EventType, EventType.id == Booking.event_type_id)
        .where(Booking.tenant_id == tenant_id, Booking.start_at >= start, Booking.start_at < end)
    )
    if host_id:
        stmt = stmt.where(Booking.host_ids.contains([host_id]))
    rows = (await session.execute(stmt)).all()
    totals: Counter[str] = Counter()
    by_type: dict[str, Counter[str]] = defaultdict(Counter)
    by_source: Counter[str] = Counter()
    by_period: dict[str, Counter[str]] = defaultdict(Counter)
    lead: list[float] = []
    tzinfo = zone(tz)
    for b, title in rows:
        totals[b.status] += 1
        by_type[title][b.status] += 1
        by_source[b.source] += 1
        by_period[period_key(b.start_at.astimezone(tzinfo).date(), group_by, cal)][b.status] += 1
        if b.status in COUNTED and b.previous_booking_id is None:
            lead.append((b.start_at - b.created_at).total_seconds() / 3600)
    lead.sort()
    held = sum(1 for _ in rows)
    visits = sum((views or {}).values())
    booked = sum(c for s, c in by_source.items() if s in {"page", "embed", "link"})
    return {
        "from": start,
        "to": end,
        "total": held,
        "by_status": dict(totals),
        "by_source": dict(by_source),
        "by_event_type": [
            {"event_type": t, **dict(c), "total": sum(c.values())}
            for t, c in sorted(by_type.items())
        ],
        "over_time": [
            {"period": p, **dict(c), "total": sum(c.values())} for p, c in sorted(by_period.items())
        ],
        "lead_time_hours": {
            "median": round(lead[len(lead) // 2], 1) if lead else None,
            "p90": round(lead[int(len(lead) * 0.9) - 1], 1)
            if len(lead) >= 2
            else (lead[0] if lead else None),
        },
        "page_views": visits,
        "conversion": round(booked / visits, 3) if visits else None,
        "cancellation_rate": round(totals["cancelled"] / held, 3) if held else None,
        "no_show_rate": round(
            totals["no_show"] / max(1, totals["no_show"] + totals["completed"]), 3
        )
        if held
        else None,
        "group_by": group_by,
        "calendar": cal,
    }


async def team(
    session: AsyncSession,
    *,
    tenant_id: str,
    start: datetime,
    end: datetime,
    tz: str = "Asia/Tehran",
) -> dict[str, Any]:
    """Load per member, how it compares to the weights, and the busy hours of the week."""
    bookings = (
        await session.scalars(
            select(Booking).where(
                Booking.tenant_id == tenant_id,
                Booking.start_at >= start,
                Booking.start_at < end,
                Booking.status.in_(tuple(COUNTED)),
            )
        )
    ).all()
    hosts = {
        h.id: h
        for h in (await session.scalars(select(Host).where(Host.tenant_id == tenant_id))).all()
    }
    load: Counter[str] = Counter()
    heat: Counter[tuple[int, int]] = Counter()
    tzinfo = zone(tz)
    for b in bookings:
        for h in b.host_ids:
            load[h] += 1
        local = b.start_at.astimezone(tzinfo)
        heat[(weekday_index(local.date()), local.hour)] += 1
    pool_rows = (await session.scalars(select(Pool).where(Pool.tenant_id == tenant_id))).all()
    return {
        "members": [
            {
                "host_id": h,
                "display_name": hosts[h].display_name if h in hosts else "",
                "bookings": n,
            }
            for h, n in load.most_common()
        ],
        "heatmap": [{"weekday": d, "hour": hr, "count": c} for (d, hr), c in sorted(heat.items())],
        "pools": [await pools.fairness(session, p) for p in pool_rows],
    }


async def reminders(
    session: AsyncSession, *, tenant_id: str, start: datetime, end: datetime
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(Reminder.channel, Reminder.status, func.count())
            .where(
                Reminder.tenant_id == tenant_id,
                Reminder.created_at >= start,
                Reminder.created_at < end,
                Reminder.audience == "guest",
            )
            .group_by(Reminder.channel, Reminder.status)
        )
    ).all()
    per: dict[str, dict[str, int]] = defaultdict(dict)
    for channel, status, n in rows:
        per[channel][status] = n
    sms = per.get("sms", {})
    return {
        "channels": [
            {
                "channel": c,
                **s,
                "delivery_rate": round(
                    (s.get("sent", 0) + s.get("fell_back", 0)) / max(1, sum(s.values())), 3
                ),
            }
            for c, s in sorted(per.items())
        ],
        "fell_back": sum(s.get("fell_back", 0) for s in per.values()),
        "sms_sent": sms.get("sent", 0) + sms.get("fell_back", 0),
    }


# --- exports -----------------------------------------------------------------------------------


def _period_csv(report: dict[str, Any], tz: str) -> bytes:
    """Export precisely the chart buckets, including zero counts for absent statuses."""
    meta = {
        "from_utc": report["from"].astimezone(UTC).isoformat(),
        "to_exclusive_utc": report["to"].astimezone(UTC).isoformat(),
        "time_zone": tz,
        "calendar": report["calendar"],
        "group_by": report["group_by"],
    }
    statuses = sorted(COUNTED | FINAL)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=[*meta, "period", "total", *statuses])
    writer.writeheader()
    for bucket in report["over_time"]:
        row = {**meta, "period": bucket["period"], "total": bucket["total"]}
        row.update({key: bucket.get(key, 0) for key in statuses})
        writer.writerow({key: _csv_safe(value) for key, value in row.items()})
    return buffer.getvalue().encode("utf-8-sig")


async def run_export(
    session: AsyncSession,
    platform: Platform,
    op: Operation,
    *,
    user_id: str,
    host_id: str | None,
    is_admin: bool,
) -> None:
    """Build the file, store it in Core ``files`` and put the signed link on the operation."""
    params = op.params
    start = (
        datetime.fromisoformat(params["from"])
        if params.get("from")
        else clock.now() - timedelta(days=90)
    )
    end = (
        datetime.fromisoformat(params["to"])
        if params.get("to")
        else clock.now() + timedelta(days=365)
    )
    if not is_admin and not host_id:
        raise ValueError("A host is required for a personal export")
    if params.get("group_by"):
        report = await overview(
            session,
            tenant_id=op.tenant_id,
            host_id=None if is_admin else host_id,
            start=start,
            end=end,
            group_by=params["group_by"],
            cal=params["cal"],
            tz=params["time_zone"],
        )
        op.result_file_id = await platform.store_file(
            filename=f"booking-counts-{params['group_by']}.csv",
            content_type="text/csv; charset=utf-8",
            data=_period_csv(report, params["time_zone"]),
            purpose="vaght_export",
            org_id=op.tenant_id,
        )
        op.status = "done"
        return
    stmt = (
        select(Booking, EventType.title)
        .join(EventType, EventType.id == Booking.event_type_id)
        .where(Booking.tenant_id == op.tenant_id, Booking.start_at >= start, Booking.start_at < end)
        .order_by(Booking.start_at)
    )
    if not is_admin and host_id:
        stmt = stmt.where(Booking.host_ids.contains([host_id]))
    if params.get("status"):
        stmt = stmt.where(Booking.status.in_(params["status"]))
    include_contact = bool(params.get("include_contact")) and (is_admin or bool(host_id))
    out: list[dict[str, Any]] = []
    for b, title in (await session.execute(stmt.limit(100_000))).all():
        guest = await session.scalar(select(Guest).where(Guest.booking_id == b.id))
        row: dict[str, Any] = {
            "booking_id": b.id,
            "status": b.status,
            "event_type": title,
            "start_utc": b.start_at.isoformat(),
            "end_utc": b.end_at.isoformat(),
            "source": b.source,
            "external_ref": b.external_ref or "",
            "host_ids": ",".join(b.host_ids),
            "location_kind": b.location_kind,
            "created_at": b.created_at.isoformat(),
            "utm_source": (b.utm or {}).get("source", ""),
            "guest_name": (guest.name if guest and guest.name else "مهمان حذف‌شده"),
        }
        if include_contact:
            row["guest_phone"] = unseal(b.tenant_id, guest.phone_enc) if guest else ""
            row["guest_email"] = unseal(b.tenant_id, guest.email_enc) if guest else ""
        out.append(row)
    if params.get("format") == "json":
        data, ctype, name = (
            json.dumps(out, ensure_ascii=False, default=str).encode(),
            "application/json",
            "bookings.json",
        )
    else:
        buffer = io.StringIO()
        fields = list(out[0]) if out else ["booking_id"]
        writer = csv.DictWriter(buffer, fieldnames=fields)
        writer.writeheader()
        for row in out:
            writer.writerow({k: _csv_safe(v) for k, v in row.items()})
        data, ctype, name = (
            ("﻿" + buffer.getvalue()).encode(),
            "text/csv; charset=utf-8",
            "bookings.csv",
        )
    op.result_file_id = await platform.store_file(
        filename=name, content_type=ctype, data=data, purpose="vaght_export", org_id=op.tenant_id
    )
    op.status = "done"


def _csv_safe(value: Any) -> Any:
    """A cell that starts with = + - @ would run as a formula in a spreadsheet."""
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


def new_operation(tenant_id: str, kind: str, params: dict[str, Any], user_id: str) -> Operation:
    now = clock.now()
    return Operation(
        id=new_id("op"),
        tenant_id=tenant_id,
        kind=kind,
        status="queued",
        params=params,
        created_by=user_id,
        expires_at=now + timedelta(days=7),
        created_at=now,
        updated_at=now,
    )
