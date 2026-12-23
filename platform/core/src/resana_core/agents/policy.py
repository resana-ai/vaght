"""What an agent may do on its own.

Every tool has a class (``read | write | outward | critical``, from the product manifest or the
tool's MCP annotations) and every agent acts under an autonomy mode for an org or a person
(``observe | suggest | act_with_approval | autonomous_within_limits``) with daily caps.

- ``read`` is always allowed.
- ``observe`` allows nothing else.
- ``critical`` always needs a person.
- ``write`` needs a person under ``suggest`` and once the daily write cap is used up.
- ``outward`` needs a person unless the mode is ``autonomous_within_limits`` and the daily outward
  cap is not used up.
- Nothing is allowed for a person whose account is disabled or erased.

:func:`decide` is the pure rule; :func:`check` reads the profile, today's ledger and one-shot
grants (left by an approval) from the database.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.ai.config import AiLayerSettings
from resana_core.kit.ids import new_id
from resana_core.models import AutonomyProfile, LedgerEntry, Membership, PolicyGrant, User

TOOL_CLASSES = ("read", "write", "outward", "critical")
AUTONOMY_MODES = ("observe", "suggest", "act_with_approval", "autonomous_within_limits")
CAP_KEYS = {"write": "write_per_day", "outward": "outward_per_day"}
PERSON_GONE = "the person this agent acts for no longer has an active account"

Verdict = Literal["allow", "approval", "deny"]


@dataclass(frozen=True, slots=True)
class Decision:
    decision: Verdict
    reason: str
    autonomy: str
    tool_class: str
    approval_id: str | None = None

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "decision": self.decision,
            "reason": self.reason,
            "autonomy": self.autonomy,
            "tool_class": self.tool_class,
        }
        if self.approval_id:
            out["approval_id"] = self.approval_id
        return out


def stricter(*classes: str | None) -> str:
    """The strictest of the given classes; unknown names count as ``critical``."""
    ranks = [TOOL_CLASSES.index(c) if c in TOOL_CLASSES else 3 for c in classes if c]
    return TOOL_CLASSES[max(ranks)] if ranks else "write"


def decide(tool_class: str, mode: str, *, caps: dict[str, int], used_today: int) -> Decision:
    tool_class = stricter(tool_class)
    if mode not in AUTONOMY_MODES:
        mode = "suggest"
    if tool_class == "read":
        return Decision("allow", "reading is always allowed", mode, tool_class)
    if mode == "observe":
        return Decision("deny", "this agent may only read", mode, tool_class)
    if tool_class == "critical":
        return Decision("approval", "critical actions always need a person", mode, tool_class)
    cap = caps.get(CAP_KEYS[tool_class])
    if tool_class == "write":
        if mode == "suggest":
            return Decision("approval", "this agent only suggests changes", mode, tool_class)
        if cap is not None and used_today >= cap:
            return Decision("approval", "the daily limit for changes is used up", mode, tool_class)
        return Decision("allow", "changes are allowed", mode, tool_class)
    if mode != "autonomous_within_limits":
        return Decision(
            "approval", "actions that leave the organization need a person", mode, tool_class
        )
    if cap is not None and used_today >= cap:
        return Decision(
            "approval", "the daily limit for outside actions is used up", mode, tool_class
        )
    return Decision("allow", "within the daily limit for outside actions", mode, tool_class)


def stricter_mode(*modes: str | None) -> str:
    """The most careful of the given autonomy modes; a run may ask for less than its profile."""
    ranks = [AUTONOMY_MODES.index(m) for m in modes if m in AUTONOMY_MODES]
    return AUTONOMY_MODES[min(ranks)] if ranks else "suggest"


def subject_user(subject: str | None) -> str:
    """``user:usr_x`` and ``usr_x`` name the same person; anything else is not a person."""
    if not subject:
        return ""
    value = subject.split(":", 1)[1] if subject.startswith("user:") else subject
    return value if value.startswith("usr_") else ""


async def person_active(session: AsyncSession, user_id: str) -> bool:
    """Whether agents may still act for this person: the account exists and is neither disabled
    nor erased. Nothing an agent does for someone outlives their account."""
    return bool(
        await session.scalar(
            select(User.id).where(
                User.id == user_id, User.disabled_at.is_(None), User.erased_at.is_(None)
            )
        )
    )


async def acts_for(session: AsyncSession, org_id: str, user_id: str) -> bool:
    """A Core run acts only for an active member of its org."""
    return bool(
        await session.scalar(
            select(Membership.user_id)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.org_id == org_id,
                Membership.user_id == user_id,
                User.disabled_at.is_(None),
                User.erased_at.is_(None),
            )
        )
    )


def default_caps(settings: AiLayerSettings) -> dict[str, int]:
    return {
        "outward_per_day": settings.agents_default_outward_per_day,
        "write_per_day": settings.agents_default_write_per_day,
    }


async def profile_for(
    session: AsyncSession, *, org_id: str, user_id: str, agent: str
) -> AutonomyProfile | None:
    """The most specific profile: person and agent, person, org and agent, then the org."""
    rows = (
        await session.scalars(
            select(AutonomyProfile).where(
                AutonomyProfile.org_id == org_id,
                AutonomyProfile.user_id.in_([user_id, ""]),
                AutonomyProfile.agent.in_([agent, "*"]),
            )
        )
    ).all()

    def rank(row: AutonomyProfile) -> tuple[int, int]:
        return (0 if row.user_id else 1, 0 if row.agent != "*" else 1)

    return min(rows, key=rank) if rows else None


def day_start(now: datetime | None = None) -> datetime:
    current = now or datetime.now(UTC)
    return current.replace(hour=0, minute=0, second=0, microsecond=0)


async def used_today(
    session: AsyncSession, *, org_id: str, user_id: str, agent: str, tool_class: str
) -> int:
    query = select(func.count()).where(
        LedgerEntry.org_id == org_id,
        LedgerEntry.tool_class == tool_class,
        LedgerEntry.at >= day_start(),
    )
    if user_id:
        query = query.where(LedgerEntry.on_behalf_of == user_id)
    else:
        query = query.where(LedgerEntry.agent == agent)
    return int(await session.scalar(query) or 0)


async def consume_grant(
    session: AsyncSession, *, org_id: str, user_id: str, agent: str, action: str
) -> str | None:
    """Use up one grant an approval left for exactly this action; returns its approval id."""
    now = datetime.now(UTC)
    grant = await session.scalar(
        select(PolicyGrant)
        .where(
            PolicyGrant.org_id == org_id,
            PolicyGrant.action == action,
            or_(PolicyGrant.agent == agent, PolicyGrant.agent == "*"),
            PolicyGrant.subject.in_([user_id, ""]),
            PolicyGrant.remaining > 0,
            PolicyGrant.expires_at > now,
        )
        .order_by(PolicyGrant.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if grant is None:
        return None
    await session.execute(
        update(PolicyGrant).where(PolicyGrant.id == grant.id).values(remaining=grant.remaining - 1)
    )
    return grant.approval_id or grant.id


async def check(
    session: AsyncSession,
    settings: AiLayerSettings,
    *,
    org_id: str,
    subject: str | None,
    agent: str,
    action: str,
    tool_class: str,
    default_autonomy: str | None = None,
    ceiling: str | None = None,
    use_grants: bool = True,
) -> Decision:
    """``ceiling`` is the autonomy a run was started with; it can only make the profile stricter."""
    user_id = subject_user(subject)
    profile = await profile_for(session, org_id=org_id, user_id=user_id, agent=agent)
    mode = profile.mode if profile else (default_autonomy or settings.agents_default_autonomy)
    if ceiling:
        mode = stricter_mode(mode, ceiling)
    if user_id and not await person_active(session, user_id):
        return Decision("deny", PERSON_GONE, mode, stricter(tool_class))
    caps = {
        **default_caps(settings),
        **{k: int(v) for k, v in (profile.caps if profile else {}).items()},
    }
    used = 0
    if tool_class in CAP_KEYS:
        used = await used_today(
            session, org_id=org_id, user_id=user_id, agent=agent, tool_class=tool_class
        )
    decision = decide(tool_class, mode, caps=caps, used_today=used)
    if decision.decision == "approval" and use_grants:
        granted = await consume_grant(
            session, org_id=org_id, user_id=user_id, agent=agent, action=action
        )
        if granted:
            return Decision(
                "allow", "a person approved this action", mode, decision.tool_class, granted
            )
    return decision


async def grant(
    session: AsyncSession,
    *,
    org_id: str,
    user_id: str,
    agent: str,
    action: str,
    approval_id: str,
    run_id: str | None,
    ttl: timedelta,
) -> None:
    now = datetime.now(UTC)
    session.add(
        PolicyGrant(
            id=new_id("pgr"),
            org_id=org_id,
            subject=user_id,
            agent=agent or "*",
            action=action,
            approval_id=approval_id,
            run_id=run_id,
            remaining=1,
            expires_at=now + ttl,
            created_at=now,
        )
    )
