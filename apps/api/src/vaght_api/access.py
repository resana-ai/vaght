"""Who may do what (spec §3 "نقش‌ها و دسترسی‌ها").

Organisation roles come from Core (OpenFGA): ``owner`` ← owner, ``admin`` ← admin, ``member`` ←
recruiter, hiring_manager, interviewer, employee, ``viewer`` ← viewer. On top of that comes the
fine-grained **coordinator** relation on a team event type or pool: a ``recruiter`` is the default
coordinator of team event types. Nobody, not even an admin, reads or connects another member's
calendar.
"""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from vaght_api.deps import PlatformDep, TenantDB
from vaght_api.errors import Problem
from vaght_api.models.hosting import Host
from vaght_api.security import CurrentPrincipal, Principal, acts_as_person

CORE_ROLES = ("owner", "admin", "recruiter", "hiring_manager", "interviewer", "employee", "viewer")


@dataclass(frozen=True, slots=True)
class Access:
    principal: Principal
    roles: frozenset[str]
    host: Host | None = field(default=None)

    @property
    def user_id(self) -> str:
        return self.principal.sub

    @property
    def tenant_id(self) -> str:
        return self.principal.org_id or ""

    @property
    def is_admin(self) -> bool:
        return bool({"owner", "admin"} & self.roles)

    @property
    def is_recruiter(self) -> bool:
        return "recruiter" in self.roles

    @property
    def is_viewer(self) -> bool:
        return "viewer" in self.roles and not self.is_member

    @property
    def is_member(self) -> bool:
        return bool(
            {"owner", "admin", "recruiter", "hiring_manager", "interviewer", "employee"}
            & self.roles
        )

    def require_member(self) -> None:
        if not self.is_member:
            raise Problem(403, "forbidden", "Not allowed", required_role="org:member")

    def require_admin(self) -> None:
        if not self.is_admin:
            raise Problem(403, "forbidden", "Not allowed", required_role="org:admin")

    def require_host(self) -> Host:
        """The caller's own host profile (their page, their calendars)."""
        self.require_member()
        if self.host is None:
            raise Problem(
                409, "host-required", "Create your booking page first", detail="onboarding"
            )
        return self.host

    def can_coordinate(self, coordinator_ids: Iterable[str] = ()) -> bool:
        """Admins and the listed coordinators; a recruiter coordinates team event types."""
        return self.is_admin or self.is_recruiter or self.user_id in set(coordinator_ids)

    def require_coordinator(self, coordinator_ids: Iterable[str] = ()) -> None:
        if not self.can_coordinate(coordinator_ids):
            raise Problem(
                403, "forbidden", "Only a coordinator can do this", required_role="coordinator"
            )

    def require_human(self) -> None:
        if not acts_as_person(self.principal):
            raise Problem(
                403, "human-action-required", "A person must do this", requires_human=True
            )


async def core_roles(platform: PlatformDep, principal: Principal) -> set[str]:
    if principal.org_id is None:
        raise Problem(400, "org-required", "Organization header required")
    held: set[str] = set()
    for role in CORE_ROLES:
        if await platform.authz_check(
            subject=principal.subject, relation=role, object=f"org:{principal.org_id}"
        ):
            held.add(role)
    return held


async def load_access(session: AsyncSession, principal: Principal, roles: Iterable[str]) -> Access:
    host = await session.scalar(
        select(Host).where(
            Host.user_id == principal.sub, Host.tenant_id == (principal.org_id or "")
        )
    )
    return Access(principal, frozenset(roles), host)


def access(scope: str, *, human: bool = False) -> Callable[..., Awaitable[Access]]:
    """Dependency: the token has ``scope``, the caller is in the organisation (a role of Core) and,
    if ``human``, is a person and not an agent."""

    async def dependency(
        request: Request, principal: CurrentPrincipal, platform: PlatformDep, session: TenantDB
    ) -> Access:
        if scope not in principal.scopes:
            raise Problem(403, "insufficient-scope", "Missing scope", required_scope=scope)
        if human and not acts_as_person(principal):
            raise Problem(
                403, "human-action-required", "A person must do this", requires_human=True
            )
        roles = await core_roles(platform, principal)
        if not roles:
            raise Problem(403, "forbidden", "Not a member of this organisation")
        result = await load_access(session, principal, roles)
        request.state.access = result
        return result

    return dependency
