import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import jwt
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import scopes as core_scopes
from resana_core.crypto import random_token, token_hash
from resana_core.errors import ProblemError
from resana_core.kit.csp import form_source
from resana_core.kit.ids import new_id
from resana_core.models import (
    AuthCode,
    BrowserSession,
    Membership,
    OAuthClient,
    OAuthConsent,
    Org,
    Product,
    RefreshToken,
    User,
)
from resana_core.registry import outside_scopes, scope_allowed
from resana_core.runtime import Runtime
from resana_core.services.accounts import avatar_color
from resana_core.settings import ClientConfig

BASE_SCOPES = ("openid", "profile", "email", "phone", "offline_access")
CORE_AUDIENCE = "resana"
CODE_TTL = timedelta(minutes=2)


class OAuthError(Exception):
    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status


@dataclass(slots=True)
class AuthorizeRequest:
    client: OAuthClient
    redirect_uri: str
    scopes: list[str]
    state: str
    code_challenge: str | None
    nonce: str | None
    resource: str | None
    prompt: str | None
    login_hint: str | None
    ui_locales: str | None


# The loopback hosts a native app may receive codes on over plain http (RFC 8252 section 7.3).
# http://[::1] is not among them: after the consent form the browser is redirected to the
# redirect_uri, which the page's Content-Security-Policy form-action has to name, and CSP has
# no syntax for an IPv6 literal (kit/csp.py).
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")


def _loopback(uri: str) -> bool:
    return (urlsplit(uri).hostname or "") in LOOPBACK_HOSTS


def redirect_allowed(client: OAuthClient, uri: str) -> bool:
    if uri in client.redirect_uris:
        return True
    if client.kind in ("public", "agent") and _loopback(uri):
        target = urlsplit(uri)
        for registered in client.redirect_uris:
            allowed = urlsplit(registered)
            if (
                _loopback(registered)
                and allowed.path == target.path
                and allowed.scheme == target.scheme
            ):
                return True
    return False


async def bootstrap_clients(session: AsyncSession, configs: list[ClientConfig]) -> None:
    for config in configs:
        client = await session.get(OAuthClient, config.id)
        secret = config.secret.get_secret_value() if config.secret else None
        if client is None:
            client = OAuthClient(id=config.id, name=config.name, kind=config.kind)
            session.add(client)
        client.name = config.name
        client.kind = config.kind
        client.secret_hash = token_hash(secret) if secret else None
        client.redirect_uris = list(config.redirect_uris)
        client.post_logout_redirect_uris = list(config.post_logout_redirect_uris)
        client.product = config.product
        client.first_party = config.first_party
        client.allowed_scopes = list(config.scopes)
        client.disabled_at = None
    await session.flush()


async def authenticate_client(
    session: AsyncSession, *, client_id: str, secret: str | None
) -> OAuthClient:
    client = await session.get(OAuthClient, client_id)
    if client is None or client.disabled_at is not None:
        raise OAuthError("invalid_client", "unknown client", 401)
    if client.secret_hash:
        if not secret or not hmac.compare_digest(client.secret_hash, token_hash(secret)):
            raise OAuthError("invalid_client", "client authentication failed", 401)
    elif client.kind not in ("public", "agent"):
        raise OAuthError("invalid_client", "client authentication failed", 401)
    return client


async def known_scopes(session: AsyncSession) -> dict[str, dict[str, str]]:
    """Every scope a token may carry: Core's own (``core.*``) and each product's."""
    scopes: dict[str, dict[str, str]] = core_scopes.catalog()
    for product in (await session.scalars(select(Product))).all():
        for scope in product.scopes:
            scopes[str(scope["name"])] = {**scope, "product": product.id}
    return scopes


async def resources(session: AsyncSession, public_url: str) -> dict[str, str]:
    """RFC 8707 resource indicators Core issues tokens for: its own MCP gateway and every
    registered product's MCP endpoint, each with the audience a token for it carries."""
    out = {f"{public_url.rstrip('/')}/mcp": f"{public_url.rstrip('/')}/mcp"}
    for product in (await session.scalars(select(Product))).all():
        url = str((product.mcp or {}).get("url") or "").rstrip("/")
        if url:
            out[url] = url
    return out


async def check_resource(session: AsyncSession, rt: Runtime, resource: str | None) -> str | None:
    if not resource:
        return None
    wanted = resource.rstrip("/")
    if wanted not in await resources(session, rt.settings.public_url):
        raise OAuthError("invalid_target", f"{resource} is not a resource this server protects")
    return wanted


async def parse_authorize(session: AsyncSession, params: dict[str, str]) -> AuthorizeRequest:
    client_id = params.get("client_id", "")
    client = await session.get(OAuthClient, client_id)
    if client is None or client.disabled_at is not None:
        raise OAuthError("invalid_client", "unknown client")
    redirect_uri = params.get("redirect_uri", "")
    if not redirect_allowed(client, redirect_uri):
        raise OAuthError("invalid_request", "redirect_uri is not registered for this client")
    if params.get("response_type") != "code":
        raise OAuthError(
            "unsupported_response_type", "only the authorization code flow is supported"
        )
    challenge = params.get("code_challenge") or None
    if challenge and params.get("code_challenge_method", "S256") != "S256":
        raise OAuthError("invalid_request", "only S256 PKCE is supported")
    if client.kind in ("public", "agent", "web") and not challenge:
        raise OAuthError("invalid_request", "PKCE (S256) is required")
    if client.grant_types and "authorization_code" not in client.grant_types:
        raise OAuthError(
            "unauthorized_client", "this client cannot use the authorization code flow"
        )
    catalog = await known_scopes(session)
    requested: list[str] = []
    for item in params.get("scope", "openid").split():
        if item.endswith(".*"):
            # "kadr.*" asks for every Kadr scope this client may hold
            requested.extend(sorted(s for s in catalog if scope_allowed(s, [item])))
        elif item == core_scopes.PLATFORM:
            requested.extend(core_scopes.defaults(client.allowed_scopes))
        else:
            requested.append(item)
    # the core scopes the client's manifest lists are its defaults unless the request names some
    requested = core_scopes.with_defaults(requested, client.allowed_scopes)
    scopes = [s for s in dict.fromkeys(requested) if s in BASE_SCOPES or s in catalog]
    if client.allowed_scopes:
        scopes = [s for s in scopes if s in BASE_SCOPES or _may_hold(s, client.allowed_scopes)]
    if client.kind in ("agent", "public") and not client.first_party:
        allowed_agent = await agent_scopes(session)
        scopes = [s for s in scopes if s in BASE_SCOPES or s in allowed_agent]
    if "openid" not in scopes:
        scopes.insert(0, "openid")
    return AuthorizeRequest(
        client=client,
        redirect_uri=redirect_uri,
        scopes=scopes,
        state=params.get("state", ""),
        code_challenge=challenge,
        nonce=params.get("nonce") or None,
        resource=params.get("resource") or None,
        prompt=params.get("prompt") or None,
        login_hint=params.get("login_hint") or None,
        ui_locales=params.get("ui_locales") or None,
    )


def _may_hold(scope: str, patterns: list[str]) -> bool:
    """A client's manifest ``scopes`` allow ``scope`` (core scopes by name, see
    :func:`resana_core.scopes.may_hold`)."""
    if scope.startswith("core."):
        return core_scopes.may_hold(scope, patterns)
    return scope_allowed(scope, patterns)


async def agent_scopes(session: AsyncSession) -> set[str]:
    """Scopes an agent or third-party MCP client may hold: the products' agent scopes and the
    scopes of Core's MCP tools."""
    out: set[str] = set(core_scopes.AGENT)
    for product in (await session.scalars(select(Product))).all():
        out.update(outside_scopes(product))
    return out


async def needs_consent(session: AsyncSession, user: User, request: AuthorizeRequest) -> bool:
    if request.client.first_party:
        return False
    consent = await session.get(OAuthConsent, (user.id, request.client.id))
    if consent is None:
        return True
    return not set(request.scopes) <= set(consent.scopes)


async def grant_consent(
    session: AsyncSession, user: User, client: OAuthClient, scopes: list[str]
) -> None:
    consent = await session.get(OAuthConsent, (user.id, client.id))
    now = datetime.now(UTC)
    if consent is None:
        session.add(
            OAuthConsent(
                user_id=user.id, client_id=client.id, scopes=sorted(set(scopes)), granted_at=now
            )
        )
    else:
        consent.scopes = sorted(set(consent.scopes) | set(scopes))
        consent.granted_at = now
    await session.flush()


async def revoke_consent(session: AsyncSession, user: User, client_id: str) -> None:
    consent = await session.get(OAuthConsent, (user.id, client_id))
    if consent is not None:
        await session.delete(consent)
    await session.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.client_id == client_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )


async def issue_code(
    session: AsyncSession,
    user: User,
    request: AuthorizeRequest,
    *,
    session_id: str,
    auth_time: datetime,
) -> str:
    code = random_token(32)
    now = datetime.now(UTC)
    catalog = await known_scopes(session)
    scopes = [
        s for s in request.scopes if user.is_staff or catalog.get(s, {}).get("staff_only") != "true"
    ]
    session.add(
        AuthCode(
            code_hash=token_hash(code),
            client_id=request.client.id,
            user_id=user.id,
            session_id=session_id,
            redirect_uri=request.redirect_uri,
            code_challenge=request.code_challenge,
            nonce=request.nonce,
            scope=" ".join(scopes),
            resource=request.resource,
            auth_time=auth_time,
            expires_at=now + CODE_TTL,
        )
    )
    if request.client.first_party:
        # signing in to a product's own client counts as using that product (contact visibility)
        await grant_consent(session, user, request.client, scopes)
    await session.flush()
    return code


def _pkce_ok(verifier: str, challenge: str) -> bool:
    digest = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return hmac.compare_digest(digest, challenge)


async def _orgs(session: AsyncSession, user_id: str) -> list[tuple[Org, str]]:
    rows = (
        await session.execute(
            select(Org, Membership.role)
            .join(Membership, Membership.org_id == Org.id)
            .where(Membership.user_id == user_id, Org.deleted_at.is_(None))
            .order_by(Org.created_at)
        )
    ).all()
    return [(org, role) for org, role in rows]


async def _audiences(session: AsyncSession, scopes: list[str], client: OAuthClient) -> list[str]:
    catalog = await known_scopes(session)
    products = {catalog[s]["product"] for s in scopes if s in catalog} - {"core"}
    if client.product:
        products.add(client.product)
    return list(dict.fromkeys([*sorted(products), CORE_AUDIENCE, *client.audiences]))


async def _tokens(
    session: AsyncSession,
    rt: Runtime,
    *,
    user: User,
    client: OAuthClient,
    scope: str,
    resource: str | None,
    nonce: str | None,
    session_id: str | None,
    auth_time: datetime,
    family_id: str | None = None,
) -> dict[str, Any]:
    settings = rt.settings
    scopes = scope.split()
    orgs = await _orgs(session, user.id)
    agent = client.kind in ("agent", "public") and not client.first_party
    audiences = await _audiences(session, scopes, client)
    if resource and resource not in audiences:
        audiences.append(resource)
    claims: dict[str, Any] = {
        "sub": user.id,
        "aud": audiences,
        "azp": client.id,
        "client_id": client.id,
        "scope": scope,
        "name": user.name,
        "email": user.email,
        "locale": user.locale,
        "orgs": [org.id for org, _ in orgs],
        "resana_actor": "agent" if agent else "user",
        "auth_time": int(auth_time.timestamp()),
        "jti": new_id("rt"),
    }
    if session_id:
        claims["sid"] = session_id
    if agent:
        claims["agent_id"] = f"agt_{client.id}"
        claims["agent_name"] = client.name
        claims["act"] = {"sub": f"agt_{client.id}"}
    access = await rt.keys.sign(claims, settings.access_token_ttl)
    body: dict[str, Any] = {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": settings.access_token_ttl,
        "scope": scope,
    }
    if "openid" in scopes:
        id_claims: dict[str, Any] = {
            "sub": user.id,
            "aud": client.id,
            "azp": client.id,
            "auth_time": int(auth_time.timestamp()),
            "name": user.name,
            "email": user.email,
            "email_verified": user.email_verified_at is not None,
            "locale": user.locale,
            "orgs": [org.id for org, _ in orgs],
        }
        if nonce:
            id_claims["nonce"] = nonce
        if session_id:
            id_claims["sid"] = session_id
        body["id_token"] = await rt.keys.sign(id_claims, settings.access_token_ttl)
    if "offline_access" in scopes or client.kind == "web":
        refresh = random_token(40)
        now = datetime.now(UTC)
        session.add(
            RefreshToken(
                id=new_id("rt"),
                token_hash=token_hash(refresh),
                family_id=family_id or new_id("rt"),
                user_id=user.id,
                client_id=client.id,
                scope=scope,
                resource=resource,
                session_id=session_id,
                created_at=now,
                expires_at=now + timedelta(days=settings.refresh_token_days),
            )
        )
        body["refresh_token"] = refresh
    await session.flush()
    return body


async def exchange_code(
    session: AsyncSession,
    rt: Runtime,
    client: OAuthClient,
    *,
    code: str,
    redirect_uri: str,
    verifier: str | None,
    resource: str | None = None,
) -> dict[str, Any]:
    row = await session.get(AuthCode, token_hash(code), with_for_update=True)
    now = datetime.now(UTC)
    if row is None or row.client_id != client.id or row.expires_at < now:
        raise OAuthError("invalid_grant", "the authorization code is invalid or expired")
    if row.used_at is not None:
        await session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == row.user_id,
                RefreshToken.client_id == client.id,
                RefreshToken.created_at >= row.auth_time,
            )
            .values(revoked_at=now)
        )
        raise OAuthError("invalid_grant", "the authorization code was already used")
    if row.redirect_uri != redirect_uri:
        raise OAuthError("invalid_grant", "redirect_uri does not match")
    if row.code_challenge and not (verifier and _pkce_ok(verifier, row.code_challenge)):
        raise OAuthError("invalid_grant", "PKCE verification failed")
    wanted = await check_resource(session, rt, resource)
    if wanted and row.resource and wanted != row.resource:
        raise OAuthError("invalid_target", "the resource differs from the one authorized")
    row.used_at = now
    user = await session.get(User, row.user_id)
    if user is None or user.disabled_at is not None:
        raise OAuthError("invalid_grant", "the account is not available")
    return await _tokens(
        session,
        rt,
        user=user,
        client=client,
        scope=row.scope,
        resource=wanted or row.resource,
        nonce=row.nonce,
        session_id=row.session_id,
        auth_time=row.auth_time,
    )


async def refresh(
    session: AsyncSession,
    rt: Runtime,
    client: OAuthClient,
    *,
    token: str,
    scope: str | None,
    resource: str | None = None,
) -> dict[str, Any]:
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash(token)).with_for_update()
    )
    now = datetime.now(UTC)
    if row is None or row.client_id != client.id:
        raise OAuthError("invalid_grant", "unknown refresh token")
    if row.used_at is not None or row.revoked_at is not None:
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id)
            .values(revoked_at=now)
        )
        raise OAuthError("invalid_grant", "refresh token reuse detected; sign in again")
    if row.expires_at < now:
        raise OAuthError("invalid_grant", "the refresh token has expired")
    user = await session.get(User, row.user_id)
    if user is None or user.disabled_at is not None:
        raise OAuthError("invalid_grant", "the account is not available")
    granted = row.scope.split()
    narrowed = [s for s in (scope or row.scope).split() if s in granted] or granted
    wanted = await check_resource(session, rt, resource)
    if wanted and row.resource and wanted != row.resource:
        raise OAuthError("invalid_target", "the resource differs from the one authorized")
    row.used_at = now
    return await _tokens(
        session,
        rt,
        user=user,
        client=client,
        scope=" ".join(narrowed),
        resource=wanted or row.resource,
        nonce=None,
        session_id=row.session_id,
        auth_time=row.created_at,
        family_id=row.family_id,
    )


def _owner(scope: str, products: dict[str, Product]) -> str | None:
    """The registered product a scope belongs to (``kadr`` for ``kadr.transfers:write``)."""
    head = scope.split(".", 1)[0] if "." in scope else None
    return head if head in products else None


def _other_product(
    products: dict[str, Product],
    client: OAuthClient,
    *,
    scope: str | None,
    audience: str | None,
    resource: str | None,
) -> Product | None:
    """The product a client_credentials request is for when it is not the caller's own: named by
    ``audience`` (its id), by ``resource`` (its ``api_url``, RFC 8707) or by the scopes it asks
    for. None for an ordinary request (the caller's own product and Core)."""
    named: set[str] = set()
    if (
        audience
        and audience in products
        and audience != client.product
        and audience not in client.audiences
    ):
        named.add(audience)
    if resource:
        wanted = resource.rstrip("/")
        named |= {
            product.id
            for product in products.values()
            if product.api_url
            and product.api_url.rstrip("/") == wanted
            and product.id != client.product
        }
    for name in (scope or "").split():
        owner = _owner(name, products)
        if owner and owner != client.product:
            named.add(owner)
    if not named:
        return None
    if len(named) > 1:
        raise OAuthError("invalid_target", "a token is for one product: ask for one at a time")
    return products[named.pop()]


async def _cross_product_token(
    rt: Runtime,
    client: OAuthClient,
    target: Product,
    *,
    scope: str | None,
    resource: str | None,
) -> dict[str, Any]:
    """A service token for another product's API: only that product's scopes which its manifest
    accepts from the caller's product (``accepts_from``) and the caller's client lists itself;
    ``aud`` is that product alone (not Core), and it lives ``CORE_CROSS_PRODUCT_TOKEN_TTL``."""
    accepted = {
        str(spec["name"])
        for spec in target.scopes
        if client.product and client.product in (spec.get("accepts_from") or [])
    }
    wanted = list(dict.fromkeys((scope or "").split()))
    if not wanted:
        raise OAuthError("invalid_scope", f"name the {target.id} scopes this token is for")
    granted = [
        s
        for s in wanted
        if s in accepted and (not client.allowed_scopes or scope_allowed(s, client.allowed_scopes))
    ]
    if not granted:
        raise OAuthError(
            "invalid_scope", f"{target.id} does not accept these scopes from this client"
        )
    audiences = [target.id]
    if resource and resource.rstrip("/") != target.id:
        audiences.append(resource.rstrip("/"))
    ttl = rt.settings.cross_product_token_ttl
    claims: dict[str, Any] = {
        "sub": client.id,
        "aud": audiences,
        "azp": client.id,
        "client_id": client.id,
        "resana_actor": client.actor or "service",
        "token_type": "service",
        "product": client.product,
        "scope": " ".join(granted),
        "jti": new_id("rt"),
    }
    token = await rt.keys.sign(claims, ttl)
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": ttl,
        "scope": " ".join(granted),
    }


async def client_credentials(
    session: AsyncSession,
    rt: Runtime,
    client: OAuthClient,
    *,
    scope: str | None,
    audience: str | None = None,
    resource: str | None = None,
) -> dict[str, Any]:
    if client.grant_types:
        if "client_credentials" not in client.grant_types:
            raise OAuthError("unauthorized_client", "this client cannot use client_credentials")
    elif client.kind != "service":
        raise OAuthError("unauthorized_client", "this client cannot use client_credentials")
    products = {p.id: p for p in (await session.scalars(select(Product))).all()}
    target = _other_product(products, client, scope=scope, audience=audience, resource=resource)
    if target is not None:
        return await _cross_product_token(rt, client, target, scope=scope, resource=resource)
    if client.allowed_scopes:
        # another product's scopes the client may ask for go only into tokens for that product
        literal = [
            p
            for p in client.allowed_scopes
            if "*" not in p and _owner(p, products) in (None, client.product)
        ]
        wanted = scope.split() if scope else literal
        granted_scopes = [s for s in dict.fromkeys(wanted) if _may_hold(s, client.allowed_scopes)]
        if scope and not granted_scopes:
            raise OAuthError("invalid_scope", "none of the requested scopes is allowed")
        # "platform", or a request naming no core scope, gets every core scope the client lists
        granted_scopes = core_scopes.with_defaults(granted_scopes, client.allowed_scopes)
        granted = " ".join(granted_scopes) or "platform"
    else:
        granted = "platform"
        if scope:
            granted = (
                " ".join(
                    s
                    for s in scope.split()
                    if s == "platform" or s.startswith(f"{client.product}.")
                )
                or "platform"
            )
    audiences = [CORE_AUDIENCE, *client.audiences]
    if client.product:
        audiences.insert(0, client.product)
    if audience:
        if audience not in audiences:
            raise OAuthError(
                "invalid_target", f"audience {audience} is not allowed for this client"
            )
        audiences = [audience, *(a for a in audiences if a != audience)]
    checked = await check_resource(session, rt, resource)
    if checked:
        audiences.append(checked)
    ttl = rt.settings.service_token_ttl
    claims: dict[str, Any] = {
        "sub": client.id,
        "aud": list(dict.fromkeys(audiences)),
        "azp": client.id,
        "client_id": client.id,
        "resana_actor": client.actor or "service",
        "token_type": "service",
        "product": client.product,
        "scope": granted,
        "jti": new_id("rt"),
    }
    if client.actor == "agent":
        claims["act"] = {"sub": client.id}
    token = await rt.keys.sign(claims, ttl)
    return {"access_token": token, "token_type": "Bearer", "expires_in": ttl, "scope": granted}


TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"  # noqa: S105 (RFC 8693 URN)
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"  # noqa: S105
JWT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"  # noqa: S105
CORE_ACTOR = "resana-core"


async def _target(session: AsyncSession, audience: str) -> tuple[Product, str]:
    """The registered product a delegated token is for, named by its id, its MCP audience or its
    MCP URL, and the audience the token carries."""
    wanted = audience.rstrip("/")
    for product in (await session.scalars(select(Product))).all():
        mcp = product.mcp or {}
        names = {product.id, str(mcp.get("audience") or ""), str(mcp.get("url") or "").rstrip("/")}
        if wanted in names - {""}:
            return product, str(mcp.get("audience") or product.id)
    raise OAuthError("invalid_target", f"{audience} is not a registered product")


async def exchange(
    session: AsyncSession,
    rt: Runtime,
    *,
    subject: dict[str, Any],
    audience: str,
    scope: str | None,
    actor: dict[str, Any],
    ttl: int | None = None,
) -> str:
    """RFC 8693: a short-lived token for one product, on behalf of ``subject`` and acted by Core.

    ``subject`` is the caller's verified claims (or ``{sub, scope, org_id}`` an agent run kept);
    ``actor`` carries ``run`` and ``agent``. Scopes are the caller's that belong to the product,
    else the product's agent scopes; ``act`` nests any actor the caller already had.
    """
    if not subject.get("sub"):
        raise OAuthError("invalid_request", "the subject has no sub")
    product, aud = await _target(session, audience)
    names = {str(s["name"]) for s in product.scopes}
    held = str(subject.get("scope") or "").split()
    asked = scope.split() if scope else held
    granted = [s for s in dict.fromkeys(asked) if s in names and (not held or s in held)]
    if not granted:
        granted = [s for s in product.agent_scopes if s in names]
    act: dict[str, Any] = {
        "sub": CORE_ACTOR,
        "run": actor.get("run"),
        "agent": actor.get("agent"),
    }
    if isinstance(subject.get("act"), dict):
        act["act"] = subject["act"]
    agent = actor.get("agent") or subject.get("agent_id")
    claims: dict[str, Any] = {
        "sub": str(subject["sub"]),
        "aud": [aud],
        "azp": subject.get("azp") or subject.get("client_id"),
        "client_id": CORE_ACTOR,
        "scope": " ".join(granted),
        "act": act,
        "resana_actor": "agent" if agent or subject.get("resana_actor") == "agent" else "user",
        "agent_id": agent,
        "org_id": subject.get("org_id"),
        "token_type": "exchanged",
        "jti": new_id("rt"),
    }
    if subject.get("product"):
        claims["product"] = subject["product"]
    return await rt.keys.sign(claims, ttl or rt.settings.mcp_delegated_token_ttl)


async def exchange_grant(
    session: AsyncSession, rt: Runtime, client: OAuthClient, form: dict[str, str]
) -> dict[str, Any]:
    """The ``token-exchange`` grant over HTTP, through :func:`exchange`."""
    if form.get("subject_token_type", ACCESS_TOKEN_TYPE) not in (ACCESS_TOKEN_TYPE, JWT_TOKEN_TYPE):
        raise OAuthError("invalid_request", "subject_token_type must be an access token")
    try:
        subject = await rt.keys.verify(form.get("subject_token", ""))
    except jwt.PyJWTError as exc:
        raise OAuthError("invalid_grant", "the subject token is invalid or expired") from exc
    audiences = subject.get("aud") or []
    audiences = [audiences] if isinstance(audiences, str) else list(audiences)
    if CORE_AUDIENCE not in audiences and not set(audiences) & set(
        await resources(session, rt.settings.public_url)
    ):
        raise OAuthError("invalid_grant", "the subject token was not issued for Resana")
    if subject.get("token_type") == "exchanged":
        raise OAuthError("invalid_grant", "a delegated token cannot be exchanged again")
    allowed = TOKEN_EXCHANGE in (client.grant_types or [])
    if not allowed and subject.get("client_id") != client.id:
        raise OAuthError("unauthorized_client", "this client cannot exchange that token")
    actor: dict[str, Any] = {}
    if form.get("actor_token"):
        if form.get("actor_token_type", JWT_TOKEN_TYPE) not in (JWT_TOKEN_TYPE, ACCESS_TOKEN_TYPE):
            raise OAuthError("invalid_request", "actor_token_type must be a JWT")
        try:
            claims = await rt.keys.verify(form["actor_token"])
        except jwt.PyJWTError as exc:
            raise OAuthError("invalid_grant", "the actor token is invalid or expired") from exc
        actor = {"run": claims.get("run"), "agent": claims.get("agent") or claims.get("agent_id")}
    target = form.get("audience") or form.get("resource")
    if not target:
        raise OAuthError("invalid_target", "name the product (audience or resource)")
    if form.get("org_id") and not subject.get("org_id"):
        orgs = subject.get("orgs") or []
        if form["org_id"] not in orgs:
            raise OAuthError("invalid_request", "the subject is not a member of that organization")
        subject = {**subject, "org_id": form["org_id"]}
    ttl = rt.settings.mcp_delegated_token_ttl
    token = await exchange(
        session, rt, subject=subject, audience=target, scope=form.get("scope"), actor=actor, ttl=ttl
    )
    granted = jwt.decode(token, options={"verify_signature": False})
    return {
        "access_token": token,
        "issued_token_type": ACCESS_TOKEN_TYPE,
        "token_type": "Bearer",
        "expires_in": ttl,
        "scope": granted.get("scope", ""),
    }


async def revoke_token(session: AsyncSession, client: OAuthClient, token: str) -> None:
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash(token))
    )
    if row is not None and row.client_id == client.id:
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id)
            .values(revoked_at=datetime.now(UTC))
        )


async def userinfo(session: AsyncSession, user: User) -> dict[str, Any]:
    orgs = await _orgs(session, user.id)
    return {
        "sub": user.id,
        "name": user.name,
        "email": user.email,
        "email_verified": user.email_verified_at is not None,
        "phone_number": user.phone,
        "phone_number_verified": user.phone_verified_at is not None,
        "locale": user.locale,
        "zoneinfo": user.timezone,
        "avatar_color": avatar_color(user.id),
        "orgs": [
            {"id": org.id, "name": org.name, "name_en": org.name_en, "slug": org.slug, "role": role}
            for org, role in orgs
        ],
    }


async def register_dynamic(
    session: AsyncSession, rt: Runtime, metadata: dict[str, Any]
) -> dict[str, Any]:
    if not rt.settings.allow_dynamic_registration:
        raise OAuthError("access_denied", "dynamic client registration is disabled", 403)
    uris = [str(u) for u in metadata.get("redirect_uris") or []]
    if not uris:
        raise OAuthError("invalid_redirect_uri", "at least one redirect_uri is required")
    for uri in uris:
        parts = urlsplit(uri)
        if parts.fragment or not parts.scheme:
            raise OAuthError("invalid_redirect_uri", f"{uri} is not allowed")
        if parts.scheme == "http" and not _loopback(uri):
            raise OAuthError(
                "invalid_redirect_uri",
                "plain http is only allowed for http://127.0.0.1 and http://localhost",
            )
        if form_source(uri) is None:
            raise OAuthError(
                "invalid_redirect_uri",
                f"{uri} cannot be named in a Content-Security-Policy (an IPv6 literal or a "
                "non-ASCII host); use a DNS name in ASCII (punycode) or 127.0.0.1",
            )
    method = str(metadata.get("token_endpoint_auth_method") or "none")
    if method not in ("none", "client_secret_basic", "client_secret_post"):
        raise OAuthError("invalid_client_metadata", "unsupported token_endpoint_auth_method")
    name = str(metadata.get("client_name") or "MCP client")[:120]
    client_id = new_id("cli")
    secret = random_token(32) if method != "none" else None
    session.add(
        OAuthClient(
            id=client_id,
            name=name,
            kind="agent",
            secret_hash=token_hash(secret) if secret else None,
            redirect_uris=uris,
            post_logout_redirect_uris=[],
            first_party=False,
            dynamic=True,
            logo_uri=metadata.get("logo_uri"),
            client_uri=metadata.get("client_uri"),
        )
    )
    await session.flush()
    body: dict[str, Any] = {
        "client_id": client_id,
        "client_id_issued_at": int(datetime.now(UTC).timestamp()),
        "client_name": name,
        "redirect_uris": uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": method,
    }
    if secret:
        body["client_secret"] = secret
        body["client_secret_expires_at"] = 0
    if metadata.get("scope"):
        body["scope"] = str(metadata["scope"])
    return body


def raise_for_problem(exc: OAuthError) -> ProblemError:
    return ProblemError(exc.status, exc.error, exc.description)


INACTIVE: dict[str, Any] = {"active": False}


async def introspect(
    session: AsyncSession, rt: Runtime, client: OAuthClient, token: str, hint: str | None
) -> dict[str, Any]:
    """RFC 7662. Only a confidential client may ask; it learns about access tokens issued to it
    or meant for its product, and about its own refresh tokens. Anything revoked, expired,
    unknown, someone else's, or belonging to a disabled or erased account is ``{"active":
    false}`` and nothing more."""
    if not client.secret_hash:
        raise OAuthError("invalid_client", "introspection needs client authentication", 401)
    if not token:
        return dict(INACTIVE)
    if token.count(".") == 2 and hint != "refresh_token":
        return await _introspect_access(session, rt, client, token)
    return await _introspect_refresh(session, client, token)


async def _introspect_access(
    session: AsyncSession, rt: Runtime, client: OAuthClient, token: str
) -> dict[str, Any]:
    try:
        claims = await rt.keys.verify(token)
    except jwt.PyJWTError:
        return dict(INACTIVE)
    raw = claims.get("aud")
    audiences = [raw] if isinstance(raw, str) else [str(a) for a in raw or []]
    owner = str(claims.get("client_id") or claims.get("azp") or "")
    if client.id != owner and not (client.product and client.product in audiences):
        return dict(INACTIVE)
    subject = str(claims.get("sub") or "")
    if claims.get("token_type") == "service" or claims.get("resana_actor") == "service":
        issued_to = await session.get(OAuthClient, subject)
        if issued_to is None or issued_to.disabled_at is not None:
            return dict(INACTIVE)
    else:
        user = await session.get(User, subject)
        if user is None or user.disabled_at is not None or user.erased_at is not None:
            return dict(INACTIVE)
        sid = claims.get("sid")
        browser = await session.get(BrowserSession, str(sid)) if sid else None
        if browser is not None and browser.revoked_at is not None:
            return dict(INACTIVE)
    out: dict[str, Any] = {
        "active": True,
        "token_type": "Bearer",
        "scope": str(claims.get("scope") or ""),
        "client_id": owner,
        "sub": subject,
        "aud": audiences,
        "iss": claims.get("iss"),
        "exp": claims.get("exp"),
        "iat": claims.get("iat"),
    }
    for name in ("jti", "act", "resana_actor", "org_id", "product"):
        if claims.get(name) is not None:
            out[name] = claims[name]
    return out


async def _introspect_refresh(
    session: AsyncSession, client: OAuthClient, token: str
) -> dict[str, Any]:
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash(token))
    )
    now = datetime.now(UTC)
    if (
        row is None
        or row.client_id != client.id
        or row.used_at is not None
        or row.revoked_at is not None
        or row.expires_at < now
    ):
        return dict(INACTIVE)
    user = await session.get(User, row.user_id)
    if user is None or user.disabled_at is not None or user.erased_at is not None:
        return dict(INACTIVE)
    return {
        "active": True,
        "token_type": "refresh_token",
        "scope": row.scope,
        "client_id": row.client_id,
        "sub": row.user_id,
        "exp": int(row.expires_at.timestamp()),
        "iat": int(row.created_at.timestamp()),
    }
