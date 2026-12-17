"""Booking lifecycle (spec §5 "چرخه‌ی وضعیت"): which move is allowed from which status."""

from typing import Literal

type Status = Literal[
    "pending_payment",
    "pending_approval",
    "confirmed",
    "rescheduled",
    "cancelled",
    "expired",
    "completed",
    "no_show",
]

ACTIVE: frozenset[str] = frozenset({"pending_payment", "pending_approval", "confirmed"})
COUNTED: frozenset[str] = ACTIVE | {"completed", "no_show"}  # fill caps and fairness windows
FINAL: frozenset[str] = frozenset({"rescheduled", "cancelled", "expired"})

TRANSITIONS: dict[str, frozenset[str]] = {
    "pending_payment": frozenset({"confirmed", "expired", "cancelled"}),
    "pending_approval": frozenset({"confirmed", "cancelled"}),
    "confirmed": frozenset({"rescheduled", "cancelled", "completed", "no_show"}),
    "no_show": frozenset({"completed", "confirmed"}),
    "completed": frozenset({"no_show"}),
    "rescheduled": frozenset(),
    "cancelled": frozenset(),
    "expired": frozenset(),
}


def can_move(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())
