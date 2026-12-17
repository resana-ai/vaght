"""Sign in with Resana: OIDC bearer tokens, scopes, active organisation and product relations.

- Tokens are verified against Resana identity's JWKS (RS256/ES256, issuer, audience).
- ``X-Resana-Org`` selects the active organisation; membership and product relations
  (e.g. ``admin``) come from Core's authorisation (OpenFGA) via the Platform API, briefly
  cached.
- Agent tokens carry an ``act`` claim (RFC 8693); "human-only" actions reject them with 403.
  Core's MCP gateway sends exchanged tokens (``token_type: exchanged``): ``aud`` = this product,
  ``sub`` = the person the agent works for, ``org_id`` = their organisation, ``scope`` = their
  scopes for this product, ``act`` = ``{sub: "resana-core", run, agent}``. The run and the agent
  are kept on the principal and in what the tool did.
- Service tokens (client credentials of a product or a customer system) carry
  ``token_type=service`` (or Resana Core's ``resana_actor=service``); they never pass a
  human-only check either.
"""

import os
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import cache
from typing import Annotated, Any

import anyio
import jwt
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from vaght_api.errors import Problem
from vaght_api.platform import Platform, get_platform
from vaght_api.settings import get_settings

bearer = HTTPBearer(auto_error=False, description="Access token from Sign in with Resana")


@dataclass(frozen=True, slots=True)
class Principal:
    sub: str
    scopes: frozenset[str]
    org_id: str | None
    token: str = field(repr=False, default="")
    name: str | None = None
    agent: str | None = None  # set when an agent acts on behalf of `sub`
    kind: str = "user"  # user | service | agent
    orgs: tuple[str, ...] = ()  # the `orgs` claim of a person's token (their organisations)
    run_id: str | None = None  # the agent run of an exchanged token (act.run)
    client_id: str | None = None  # the OAuth client that obtained the token (azp / client_id)
    product: str | None = None
    assistant: bool = False  # the agent is Resana's own, not an outside app's

    @property
    def is_agent(self) -> bool:
        return self.agent is not None

    @property
    def is_human(self) -> bool:
        """A person acting for themselves — not an agent, not a service account."""
        return self.kind == "user" and self.agent is None

    @property
    def subject(self) -> str:
        return f"user:{self.sub}"


# Set by mcp/registry.py around the one route behind a tool, after the tool's approval gate let it
# pass: the route then takes the agent for the person it acts for. Never set for a request from
# outside, and never enough for money, roles or staff work, which ask for ``is_human`` itself.
CLEARED: ContextVar[Principal | None] = ContextVar("vaght_cleared", default=None)


def acts_as_person(principal: Principal) -> bool:
    """A person, or Resana's own assistant inside a tool whose gate was passed."""
    return principal.is_human or (principal.assistant and CLEARED.get() is principal)


@cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(str(get_settings().oidc_jwks_url), cache_keys=True, lifespan=300)


async def decode_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        key = await anyio.to_thread.run_sync(_jwks().get_signing_key_from_jwt, token)
        claims: dict[str, Any] = jwt.decode(
            token,
            key.key,
            algorithms=["RS256", "ES256"],
            audience=[settings.oidc_audience, *settings.oidc_user_audiences],
            issuer=str(settings.oidc_issuer).rstrip("/"),
            options={"require": ["exp", "iat", "sub"]},
        )
    except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
        raise Problem(401, "invalid-token", "Invalid or expired token") from exc
    return claims


def actor_of(act: Any) -> tuple[str | None, str | None]:
    """(agent, run id) of an RFC 8693 ``act`` claim; a nested ``act`` (a chain of delegations)
    keeps the outermost actor and the first run id found along the chain."""
    if not isinstance(act, dict) or not act.get("sub"):
        return None, None
    agent = str(act.get("agent") or act["sub"])
    chain: Any = act
    while isinstance(chain, dict):
        run = chain.get("run") or chain.get("run_id")
        if run:
            return agent, str(run)[:120]
        chain = chain.get("act")
    return agent, None


# What the owner of this Resana opened to its own assistant alone (Core's manifest: ``outside:
# false``). It works through a tool of ``mcp/`` and that tool's gate; an agent that calls the API
# itself does not hold these scopes.
ASSISTANT_SCOPES = frozenset(
    {
        "vaght.event_types:write",
        "vaght.schedules:read",
        "vaght.schedules:write",
    }
)
CORE = "resana-core"


def _is_ours(claims: dict[str, Any]) -> bool:
    """Whether Resana's own assistant is acting. Core's exchange keeps the client that asked first in
    ``azp``: Core itself for a run, or its chat. An outside app or an API key has its own there."""
    listed = os.environ.get("CORE_ASSISTANT_CLIENTS", "resana-copilot").replace(" ", "").split(",")
    act = claims.get("act")
    by_core = isinstance(act, dict) and act.get("sub") == CORE and not act.get("act")
    ours = {CORE, *listed} - {""}
    return by_core and claims.get("token_type") == "exchanged" and claims.get("azp") in ours


def without_tools(principal: Principal) -> Principal:
    """The caller of a route itself: an agent keeps no scope that is for tools only."""
    if not principal.is_agent:
        return principal
    return replace(principal, scopes=principal.scopes - ASSISTANT_SCOPES)


def principal_from_claims(claims: dict[str, Any], token: str, org_id: str | None) -> Principal:
    # A delegation is scoped by Core, even when this person belongs to several workspaces.
    if (
        claims.get("token_type") == "exchanged"
        and org_id is not None
        and org_id != claims.get("org_id")
    ):
        raise Problem(403, "org-mismatch", "Delegation is not valid for this organization")
    scope = claims.get("scope", "")
    scopes = frozenset(scope.split() if isinstance(scope, str) else scope)
    agent, run_id = actor_of(claims.get("act"))
    service = claims.get("token_type") == "service" or claims.get("resana_actor") == "service"
    kind = "agent" if agent else "service" if service else "user"
    client = claims.get("azp") or claims.get("client_id")
    # an exchanged token names the organisation itself; a person's token comes with the header,
    # else their first organisation (as Core's own gateway does); membership is checked per call
    orgs = tuple(str(o) for o in claims.get("orgs") or [])
    if claims.get("token_type") == "exchanged":
        orgs = (str(claims["org_id"]),) if claims.get("org_id") else ()
    org = org_id or claims.get("org_id") or (orgs[0] if orgs else None)
    return Principal(
        sub=str(claims["sub"]),
        scopes=scopes,
        org_id=str(org) if org else None,
        token=token,
        name=claims.get("name"),
        agent=agent,
        kind=kind,
        orgs=orgs,
        run_id=run_id,
        client_id=str(client) if client else None,
        product=claims.get("product"),
        assistant=agent is not None and _is_ours(claims),
    )


async def current_principal(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    x_resana_org: Annotated[
        str | None, Header(description="Active organisation id (org_…)")
    ] = None,
) -> Principal:
    if creds is None:
        raise Problem(401, "unauthenticated", "Authentication required")
    cleared = CLEARED.get()
    if cleared is not None and cleared.token == creds.credentials:
        return cleared  # the token was checked a moment ago, in the tool that calls this route
    claims = await decode_token(creds.credentials)
    return without_tools(principal_from_claims(claims, creds.credentials, x_resana_org))


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_scope(scope: str) -> Callable[..., Awaitable[Principal]]:
    async def dependency(principal: CurrentPrincipal) -> Principal:
        if scope not in principal.scopes:
            raise Problem(403, "insufficient-scope", "Missing scope", required_scope=scope)
        return principal

    return dependency


async def ensure_relation(platform: Platform, principal: Principal, *relations: str) -> str:
    """Return the first relation the principal holds on its active org, or raise 403."""
    if principal.org_id is None:
        raise Problem(400, "org-required", "Organization header required")
    for relation in relations:
        if await platform.authz_check(
            subject=principal.subject, relation=relation, object=f"org:{principal.org_id}"
        ):
            return relation
    raise Problem(403, "forbidden", "Not allowed", required_relation=list(relations))


def require(
    scope: str, *relations: str, human_only: bool = False
) -> Callable[..., Awaitable[Principal]]:
    """Scope + org membership/relation (+ optionally "a person, not an agent") in one dependency.

    ``require("vaght.bookings:write", "admin", "admin")`` passes if the token has the
    scope and the user holds any of the relations on the ``X-Resana-Org`` organisation
    (default: ``member``).
    """

    async def dependency(
        request: Request,
        principal: CurrentPrincipal,
        platform: Annotated[Platform, Depends(get_platform)],
    ) -> Principal:
        if scope not in principal.scopes:
            raise Problem(403, "insufficient-scope", "Missing scope", required_scope=scope)
        if human_only and principal.is_agent and not acts_as_person(principal):
            raise Problem(403, "human-only", "Only a person can do this")
        relation = await ensure_relation(platform, principal, *(relations or ("member",)))
        request.state.relation = relation
        return principal

    return dependency
