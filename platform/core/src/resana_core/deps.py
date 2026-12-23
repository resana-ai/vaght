import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import jwt
from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import scopes as core_scopes
from resana_core.errors import ProblemError, insufficient_scope, not_found
from resana_core.models import IdempotencyRecord, Membership, OAuthClient, Org, User
from resana_core.runtime import Runtime
from resana_core.services import installs


def runtime(request: Request) -> Runtime:
    rt: Runtime = request.app.state.rt
    return rt


Rt = Annotated[Runtime, Depends(runtime)]


async def db_session(rt: Rt) -> AsyncIterator[AsyncSession]:
    async with rt.sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


Db = Annotated[AsyncSession, Depends(db_session, scope="function")]


@dataclass(slots=True)
class Caller:
    kind: str
    sub: str
    client_id: str
    product: str | None
    scopes: frozenset[str]
    claims: dict[str, Any] = field(repr=False)
    user: User | None = None

    @property
    def actor(self) -> dict[str, str]:
        if self.kind == "agent":
            return {
                "type": "agent",
                "id": str(self.claims.get("agent_id")),
                "on_behalf_of": self.sub,
            }
        return {"type": self.kind, "id": self.sub}

    @property
    def me(self) -> User:
        if self.user is None:
            raise ProblemError(403, "forbidden", "this endpoint needs a user token")
        return self.user

    @property
    def product_or_core(self) -> str:
        return self.product or "core"


async def caller(request: Request, rt: Rt, session: Db) -> Caller:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise ProblemError(401, "unauthenticated", "a bearer token is required")
    try:
        claims = await rt.keys.verify(header[7:].strip(), audience="resana")
    except jwt.PyJWTError as exc:
        raise ProblemError(401, "invalid_token", "the access token is invalid or expired") from exc
    kind = str(claims.get("resana_actor") or "user")
    client_id = str(claims.get("client_id") or claims.get("azp") or "")
    scopes = frozenset(str(claims.get("scope") or "").split())
    if claims.get("token_type") == "service" or kind == "service":
        _check_scopes(request, scopes)
        return Caller(
            "service", str(claims["sub"]), client_id, claims.get("product"), scopes, claims
        )
    user = await session.get(User, str(claims["sub"]))
    if user is None or user.disabled_at is not None:
        raise ProblemError(401, "invalid_token", "the account is not available")
    _check_scopes(request, scopes)
    client = await session.get(OAuthClient, client_id) if client_id else None
    return Caller(
        kind, user.id, client_id, client.product if client else None, scopes, claims, user
    )


def _check_scopes(request: Request, scopes: frozenset[str]) -> None:
    """403 ``insufficient_scope`` unless the token holds every scope the Platform API route needs
    (:mod:`resana_core.scopes`); a route the table does not name is refused."""
    route = request.scope.get("route")
    path = str(getattr(route, "path", "") or "")
    if not path.startswith(core_scopes.PREFIX):
        return
    needed = core_scopes.required(request.method, path)
    if needed is None:
        raise ProblemError(403, "insufficient_scope", "this route declares no scope")
    if core_scopes.missing(needed, scopes):
        raise insufficient_scope(needed)


Authed = Annotated[Caller, Depends(caller)]
OrgHeader = Annotated[str | None, Header(alias="X-Resana-Org")]


def org_hint(request: Request) -> str | None:
    """The org a call is about: ``X-Resana-Org`` (Kadr, Ahanroba, Pazira), else the ``org_id``
    (Fori, Moaref) or ``tenant`` (Niroo) query parameter. Bodies may also carry one; routes pass
    that to :func:`org_scope` first."""
    return (
        request.headers.get("x-resana-org")
        or request.query_params.get("org_id")
        or request.query_params.get("tenant")
        or None
    )


OrgHint = Annotated[str | None, Depends(org_hint)]
IdemHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


async def require_service(who: Authed) -> Caller:
    if who.kind != "service" or not who.product:
        raise ProblemError(403, "forbidden", "this endpoint is for product services")
    return who


async def require_user(who: Authed) -> Caller:
    if who.user is None:
        raise ProblemError(403, "forbidden", "this endpoint needs a user token")
    return who


ServiceCaller = Annotated[Caller, Depends(require_service)]
UserCaller = Annotated[Caller, Depends(require_user)]


async def org_scope(
    session: AsyncSession, who: Caller, org_id: str | None, *, closed_ok: bool = False
) -> str:
    """The org a call acts on; 404 when it does not exist, the caller is not a member, or it is
    closed (unless ``closed_ok``: the route then refuses what a closed org may not do). A service
    token acts only in an org that installed its product: 403 ``org_not_installed`` otherwise."""
    if not org_id:
        raise ProblemError(
            400, "org_required", "name the organization (X-Resana-Org header or org_id)"
        )
    org = await session.get(Org, org_id)
    if org is None or (org.deleted_at is not None and not closed_ok):
        raise ProblemError(404, "not_found", "organization not found")
    if who.user is not None:
        member = await session.scalar(
            select(Membership.role).where(
                Membership.org_id == org_id, Membership.user_id == who.user.id
            )
        )
        if member is None:
            raise ProblemError(404, "not_found", "organization not found")
    elif not who.product or not await installs.installed(session, org_id, who.product):
        raise ProblemError(
            403,
            "org_not_installed",
            f"{who.product or 'this client'} is not installed for this organization",
            org_id=org_id,
            product=who.product,
        )
    return org_id


async def load_owned[T](
    session: AsyncSession,
    model: type[T],
    ident: Any,
    who: Caller,
    *,
    what: str,
    org: str | None = None,
    product_attr: str | None = "product",
    owner_attr: str | None = None,
    closed_ok: bool = False,
    lock: bool = False,
) -> T:
    """The row ``ident`` of ``model`` when the caller owns it; 404 otherwise, never 403, so ids
    cannot be probed.

    A row with an ``org_id`` must be in an org the caller may act in (a member's org; for a
    service token an org that installed its product, see :func:`org_scope`) and in ``org`` when
    the call names one. A service token must also be the row's product (``product_attr``) where
    rows belong to one product. A row without an org belongs to a person (``owner_attr``)."""
    row = await session.get(model, ident, with_for_update=lock)
    if row is None:
        raise not_found(what)
    row_org = getattr(row, "org_id", None)
    if org and row_org != org:
        raise not_found(what)
    if who.user is None and product_attr and getattr(row, product_attr) != who.product:
        raise not_found(what)
    if row_org is not None:
        try:
            await org_scope(session, who, row_org, closed_ok=closed_ok)
        except ProblemError as exc:
            raise not_found(what) from exc
    elif who.user is not None and (owner_attr is None or getattr(row, owner_attr) != who.user.id):
        raise not_found(what)
    return row


IDEMPOTENCY_STALE = timedelta(minutes=2)  # a "running" key older than this was abandoned


def org_of(request: Request) -> str:
    return org_hint(request) or ""


async def request_hash(request: Request, who: Caller) -> str:
    """SHA-256 of the canonical request an Idempotency-Key answers: method, path and query, the
    org named, the caller (token subject and client) and the body (JSON with sorted keys, so
    spacing and key order do not count)."""
    raw = await request.body()
    try:
        body = (
            json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            if raw
            else ""
        ).encode()
    except ValueError:
        body = raw
    query = "&".join(f"{k}={v}" for k, v in sorted(request.query_params.multi_items()))
    head = "\n".join(
        (request.method, request.url.path, query, org_of(request), who.kind, who.sub, who.client_id)
    )
    return hashlib.sha256(head.encode() + b"\n" + body).hexdigest()


@dataclass(slots=True, frozen=True)
class _Seen:
    request_hash: str | None
    state: str
    status_code: int
    response: dict[str, Any]


async def _claim(session: AsyncSession, scope: str, key: str, fingerprint: str) -> _Seen | None:
    """Take the key for this request in a transaction of its own, committed at once, so a second
    request with the key sees it while the first is running. None when taken; else what the key
    already holds."""
    now = datetime.now(UTC)
    async with AsyncSession(session.bind) as side, side.begin():
        taken = await side.execute(
            insert(IdempotencyRecord)
            .values(
                scope=scope,
                key=key,
                status_code=0,
                response={},
                created_at=now,
                request_hash=fingerprint,
                state="running",
            )
            .on_conflict_do_nothing()
            .returning(IdempotencyRecord.key)
        )
        if taken.first() is not None:
            return None
        row = await side.get(IdempotencyRecord, (scope, key), with_for_update=True)
        if row is None:  # released between the two statements: take it now
            side.add(
                IdempotencyRecord(
                    scope=scope,
                    key=key,
                    status_code=0,
                    response={},
                    created_at=now,
                    request_hash=fingerprint,
                    state="running",
                )
            )
            return None
        if row.state == "running" and row.created_at < now - IDEMPOTENCY_STALE:
            row.created_at, row.request_hash = now, fingerprint  # its request died: take over
            return None
        return _Seen(row.request_hash, row.state, row.status_code, dict(row.response))


async def _release(session: AsyncSession, scope: str, key: str, fingerprint: str) -> None:
    """The request failed: free the key, so the same request may be retried with it."""
    async with AsyncSession(session.bind) as side, side.begin():
        await side.execute(
            delete(IdempotencyRecord).where(
                IdempotencyRecord.scope == scope,
                IdempotencyRecord.key == key,
                IdempotencyRecord.state == "running",
                IdempotencyRecord.request_hash == fingerprint,
            )
        )


async def idempotent(
    session: AsyncSession,
    *,
    request: Request,
    who: Caller,
    scope: str,
    key: str | None,
    status_code: int,
    compute: Callable[[], Awaitable[dict[str, Any]]],
) -> JSONResponse:
    """Answers a write once per ``Idempotency-Key`` (draft-ietf-httpapi-idempotency-key-header):
    the same request again replays the stored answer (``Idempotent-Replayed: true``); the key
    with another request is 422 ``idempotency_key_reused``; the key while its first request is
    still running is 409 ``idempotency_key_in_flight``."""
    if not key:
        return JSONResponse(await compute(), status_code=status_code)
    fingerprint = await request_hash(request, who)
    seen = await _claim(session, scope, key, fingerprint)
    if seen is not None:
        if seen.request_hash is not None and seen.request_hash != fingerprint:
            raise ProblemError(
                422,
                "idempotency_key_reused",
                "this Idempotency-Key was used for a different request; use a new key",
            )
        if seen.state == "running":
            raise ProblemError(
                409,
                "idempotency_key_in_flight",
                "a request with this Idempotency-Key is still being processed; retry later",
                retry_after=1,
            )
        return JSONResponse(
            seen.response, status_code=seen.status_code, headers={"Idempotent-Replayed": "true"}
        )
    try:
        body = await compute()
    except BaseException:
        await _release(session, scope, key, fingerprint)
        raise
    await session.execute(
        update(IdempotencyRecord)
        .where(IdempotencyRecord.scope == scope, IdempotencyRecord.key == key)
        .values(status_code=status_code, response=body, state="done", request_hash=fingerprint)
    )
    return JSONResponse(body, status_code=status_code)
