"""The current time for business rules (holds, reminders, no-shows, deadlines).

One function so tests and the demo seed can freeze or move time instead of sleeping; production
code never calls ``datetime.now`` for a rule directly, and model defaults use it too.
"""

from datetime import UTC, datetime, timedelta

_offset = timedelta(0)
_frozen: datetime | None = None


def now() -> datetime:
    return (_frozen or datetime.now(UTC)) + _offset


def travel(delta: timedelta) -> None:
    """Move the clock (tests and demo data only)."""
    global _offset
    _offset += delta


def freeze(at: datetime) -> None:
    """Stop the clock at ``at`` (tests only); :func:`travel` still moves it."""
    global _frozen, _offset
    _frozen, _offset = at, timedelta(0)


def reset() -> None:
    global _frozen, _offset
    _frozen, _offset = None, timedelta(0)
