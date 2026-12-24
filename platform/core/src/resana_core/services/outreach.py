"""Outreach sequences: steps sent within a send window and a daily cap, stopped on reply.

A product (Ahanroba campaigns) creates a sequence with its steps and enrollments; the worker sends
due steps through :mod:`resana_core.services.comms`, so delivery, retries, suppressions and the
``core.message.*`` events are the same as for one-off messages. Recipients and template variables
are sealed at rest.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.crypto import seal, unseal
from resana_core.errors import ProblemError, conflict, invalid, not_found
from resana_core.idempotency import KeyReusedError
from resana_core.kit.ids import new_id
from resana_core.models import Enrollment, Message, Sequence
from resana_core.runtime import Runtime
from resana_core.services import comms, sendwindow

log = structlog.get_logger(__name__)

_VAR = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
SEQUENCE_STATES = ("active", "paused", "cancelled")


def render(text: str, variables: dict[str, Any]) -> str:
    return _VAR.sub(lambda m: str(variables.get(m.group(1), "")), text or "")


def _when(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise invalid("dates must be ISO 8601", field="not_before") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _steps(payload: dict[str, Any], default_delay: int) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for index, raw in enumerate(payload.get("steps") or [], start=1):
        step = dict(raw)
        step["order"] = int(step.get("order") or index)
        if step.get("channel") not in comms.CHANNELS:
            raise invalid(f"step {step['order']} has no supported channel", field="steps")
        if not str(step.get("body") or "").strip():
            raise invalid(f"step {step['order']} has no body", field="steps")
        step["delay_days"] = max(0, int(step.get("delay_days", 0 if index == 1 else default_delay)))
        steps.append(step)
    if not steps:
        raise invalid("a sequence needs at least one step", field="steps")
    return sorted(steps, key=lambda s: int(s["order"]))


async def create(
    session: AsyncSession, rt: Runtime, *, org_id: str, product: str, payload: dict[str, Any]
) -> Sequence:
    steps = _steps(payload, rt.settings.sequence_step_delay_days)
    window = sendwindow.validate(dict(payload.get("send_window") or {}), rt.settings.time_zone)
    sequence = Sequence(
        id=new_id("seq"),
        org_id=org_id,
        product=product,
        ref=(str(payload["ref"])[:120] if payload.get("ref") else None),
        status="active",
        sender=dict(payload.get("sender") or {}),
        steps=steps,
        send_window=window,
        stop_on_reply=bool(payload.get("stop_on_reply", True)),
    )
    session.add(sequence)
    await session.flush()
    now = datetime.now(UTC)
    for raw in payload.get("enrollments") or []:
        await enroll(session, sequence, raw, now=now)
    await session.flush()
    return sequence


async def enroll(
    session: AsyncSession, sequence: Sequence, raw: dict[str, Any], *, now: datetime
) -> Enrollment:
    if not raw.get("ref"):
        raise invalid("each enrollment needs a ref", field="enrollments")
    to = raw.get("to") or {}
    if not isinstance(to, dict) or not (to.get("email") or to.get("phone") or to.get("chat_id")):
        raise invalid("each enrollment needs an email, phone or chat_id", field="enrollments")
    first = sequence.steps[0]
    due = _when(raw["not_before"]) if raw.get("not_before") else now
    enrollment = Enrollment(
        id=new_id("enr"),
        sequence_id=sequence.id,
        org_id=sequence.org_id,
        ref=str(raw["ref"])[:120],
        recipient_sealed=seal(json.dumps(to), purpose="enrollment", context=sequence.id),
        contact_hashes={str(k): str(v) for k, v in dict(raw.get("contact_hashes") or {}).items()},
        variables_sealed=seal(
            json.dumps(dict(raw.get("variables") or {})), purpose="enrollment", context=sequence.id
        ),
        channels=[str(c) for c in raw["channels"]] if raw.get("channels") else None,
        next_step=int(first["order"]),
        due_at=due + timedelta(days=int(first.get("delay_days") or 0)),
        status="active",
    )
    session.add(enrollment)
    return enrollment


async def get(
    session: AsyncSession, sequence_id: str, *, product: str, org_id: str | None
) -> Sequence:
    sequence = await session.get(Sequence, sequence_id)
    if sequence is None or sequence.product != product or (org_id and sequence.org_id != org_id):
        raise not_found("sequence")
    return sequence


async def enrollments(session: AsyncSession, sequence: Sequence) -> list[Enrollment]:
    return list(
        (
            await session.scalars(
                select(Enrollment)
                .where(Enrollment.sequence_id == sequence.id)
                .order_by(Enrollment.created_at)
            )
        ).all()
    )


def enrollment_view(enrollment: Enrollment) -> dict[str, Any]:
    return {
        "id": enrollment.id,
        "enrollment_id": enrollment.id,
        "ref": enrollment.ref,
        "status": enrollment.status,
        "next_step": enrollment.next_step,
        "due_at": enrollment.due_at.isoformat(),
        "stopped_reason": enrollment.stopped_reason,
    }


async def view(session: AsyncSession, sequence: Sequence) -> dict[str, Any]:
    return {
        "id": sequence.id,
        "sequence_id": sequence.id,
        "org_id": sequence.org_id,
        "ref": sequence.ref,
        "status": sequence.status,
        "steps": sequence.steps,
        "send_window": sequence.send_window,
        "stop_on_reply": sequence.stop_on_reply,
        "enrollments": [enrollment_view(e) for e in await enrollments(session, sequence)],
    }


async def set_status(session: AsyncSession, sequence: Sequence, status: str) -> Sequence:
    if status not in SEQUENCE_STATES:
        raise invalid("status must be active, paused or cancelled", field="status")
    if sequence.status in ("cancelled", "completed") and status != sequence.status:
        raise conflict(f"the sequence is {sequence.status}")
    sequence.status = status
    if status == "cancelled":
        for enrollment in await enrollments(session, sequence):
            if enrollment.status == "active":
                enrollment.status = "stopped"
                enrollment.stopped_reason = "cancelled"
    return sequence


async def enrollment_of(
    session: AsyncSession, sequence: Sequence, enrollment_id: str
) -> Enrollment:
    enrollment = await session.get(Enrollment, enrollment_id, with_for_update=True)
    if enrollment is None or enrollment.sequence_id != sequence.id:
        raise not_found("enrollment")
    return enrollment


def stop(enrollment: Enrollment, reason: str) -> Enrollment:
    if enrollment.status in ("active", "replied"):
        enrollment.status = "stopped"
        enrollment.stopped_reason = (reason or "stopped")[:80]
    return enrollment


def resume(enrollment: Enrollment, not_before: Any) -> Enrollment:
    if enrollment.status not in ("active", "replied", "stopped") or enrollment.stopped_reason in (
        "suppressed",
        "bounced",
        "cancelled",
    ):
        raise conflict(f"the enrollment is {enrollment.status} and cannot resume")
    enrollment.status = "active"
    enrollment.stopped_reason = None
    if not_before:
        enrollment.due_at = _when(not_before)
    return enrollment


async def _sent_today(session: AsyncSession, sequence: Sequence) -> int:
    since = datetime.now(UTC) - timedelta(hours=24)
    address = (sequence.sender or {}).get("address")
    peers = select(Sequence.id).where(Sequence.org_id == sequence.org_id)
    if address:
        peers = peers.where(Sequence.sender["address"].astext == str(address))
    else:
        peers = peers.where(Sequence.id == sequence.id)
    count = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.sequence_id.in_(peers), Message.created_at > since)
    )
    return int(count or 0)


async def send_step(
    session: AsyncSession, rt: Runtime, sequence: Sequence, enrollment: Enrollment
) -> str:
    step = next((s for s in sequence.steps if int(s["order"]) == enrollment.next_step), None)
    if step is None:
        enrollment.status = "completed"
        return "completed"
    channel = str(step["channel"])
    to = json.loads(unseal(enrollment.recipient_sealed, purpose="enrollment", context=sequence.id))
    variables = (
        json.loads(unseal(enrollment.variables_sealed, purpose="enrollment", context=sequence.id))
        if enrollment.variables_sealed
        else {}
    )
    address = {"email": to.get("email"), "sms": to.get("phone")}.get(channel) or to.get("chat_id")
    outcome = "skipped"
    if address and (not enrollment.channels or channel in enrollment.channels):
        headers: dict[str, str] = {}
        unsubscribe = variables.get("list_unsubscribe_url") or variables.get("unsubscribe_url")
        if channel == "email" and unsubscribe:
            headers = {
                "List-Unsubscribe": f"<{unsubscribe}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            }
        try:
            message = await comms.enqueue(
                session,
                product=sequence.product,
                channel=channel,
                to=str(address),
                subject=render(str(step.get("subject") or ""), variables) or None,
                body=render(str(step.get("body") or ""), variables),
                org_id=sequence.org_id,
                locale=str(variables.get("locale") or "fa"),
                transactional=False,
                kind="sequence",
                ref=sequence.ref,
                from_name=(sequence.sender or {}).get("display_name"),
                headers=headers,
                recipient_hash=(enrollment.contact_hashes or {}).get(channel),
                sequence={
                    "sequence_id": sequence.id,
                    "enrollment_id": enrollment.id,
                    "enrollment_ref": enrollment.ref,
                    "step": int(step["order"]),
                },
                idempotency_key=f"seq:{enrollment.id}:{step['order']}",
            )
        except KeyReusedError:
            # this step already went out with other words (comms logged it): not sent twice
            message = None
        outcome = message.status if message is not None else "refused"
    later = [s for s in sequence.steps if int(s["order"]) > enrollment.next_step]
    if not later:
        enrollment.status = "completed"
    else:
        following = later[0]
        enrollment.next_step = int(following["order"])
        enrollment.due_at = datetime.now(UTC) + timedelta(
            days=int(following.get("delay_days", rt.settings.sequence_step_delay_days))
        )
    return outcome


async def tick(rt: Runtime) -> int:
    """Send the steps that are due, within each sequence's window and its sender's daily cap."""
    processed = 0
    async with rt.sessionmaker() as session, session.begin():
        now = datetime.now(UTC)
        rows = (
            await session.execute(
                select(Enrollment, Sequence)
                .join(Sequence, Sequence.id == Enrollment.sequence_id)
                .where(
                    Enrollment.status == "active",
                    Enrollment.due_at <= now,
                    Sequence.status == "active",
                )
                .order_by(Enrollment.due_at)
                .limit(rt.settings.sequence_batch_size)
                .with_for_update(of=Enrollment, skip_locked=True)
            )
        ).all()
        if not rows:
            return 0
        official = await sendwindow.holiday_set(session, now.date())
        sent: dict[str, int] = {}
        for enrollment, sequence in rows:
            window = sendwindow.from_payload(
                sequence.send_window or {}, rt.settings.time_zone, official
            )
            if not window.is_open(now):
                enrollment.due_at = window.next_open(now)
                continue
            cap = int((sequence.sender or {}).get("daily_cap") or rt.settings.sequence_daily_cap)
            if sequence.id not in sent:
                sent[sequence.id] = await _sent_today(session, sequence)
            if sent[sequence.id] >= cap:
                enrollment.due_at = window.next_open(
                    now + timedelta(hours=rt.settings.sequence_retry_hours)
                )
                continue
            try:
                async with session.begin_nested():
                    await send_step(session, rt, sequence, enrollment)
            except ProblemError as exc:
                log.warning("outreach.step_deferred", enrollment_id=enrollment.id, problem=exc.code)
                enrollment.due_at = window.next_open(
                    now + timedelta(hours=rt.settings.sequence_retry_hours)
                )
                continue
            sent[sequence.id] += 1
            processed += 1
        for sequence in {s.id: s for _, s in rows}.values():
            remaining = await session.scalar(
                select(func.count())
                .select_from(Enrollment)
                .where(
                    Enrollment.sequence_id == sequence.id,
                    Enrollment.status.in_(("active", "replied")),
                )
            )
            if not remaining:
                sequence.status = "completed"
    return processed
