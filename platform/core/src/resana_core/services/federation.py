"""Sign in with another identity provider (Google, Microsoft, GitHub, LinkedIn or any OpenID
Connect provider).

One generic OpenID Connect client drives every provider from its discovery document: an
authorization-code request with PKCE (S256), ``state`` and ``nonce`` kept in a sealed, short-lived
cookie, a confidential token request, and an id_token verified against the provider's own JWKS
(signature, issuer, audience, expiry, nonce). GitHub has no OpenID Connect sign-in, so a small
adapter reads the account and its verified e-mail from GitHub's API instead.

A provider account is linked to a Resana account by (provider, subject); the first time, by a
verified e-mail address when the provider vouches for it. An address the provider has not verified
never creates or links an account.
"""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.crypto import CryptoError, random_token, seal, unseal
from resana_core.errors import ProblemError
from resana_core.kit.ids import new_id
from resana_core.kit.text import normalize_email
from resana_core.models import FederatedIdentity, User
from resana_core.runtime import Runtime
from resana_core.services import accounts
from resana_core.settings import LoginProvider, Settings

log = structlog.get_logger(__name__)

COOKIE = "resana_federation"
COOKIE_PATH = "/signin/"
PURPOSE = "federation"
# Asymmetric algorithms only: an id_token signed with a shared secret or not at all is refused.
SIGNING_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)
LEEWAY_SECONDS = 60
PROFILE_CLAIMS = (
    "name",
    "given_name",
    "family_name",
    "preferred_username",
    "picture",
    "locale",
    "tid",
    "hd",
    "login",
    "html_url",
)


@dataclass(frozen=True, slots=True)
class Endpoints:
    authorize_url: str
    token_url: str
    issuer: str | None = None
    jwks_uri: str | None = None
    userinfo_url: str | None = None
    algorithms: frozenset[str] = SIGNING_ALGORITHMS


@dataclass(slots=True)
class Identity:
    """What a provider says about the person who just signed in there."""

    provider: str
    subject: str
    email: str | None
    email_verified: bool
    name: str
    profile: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class _Cached:
    expires: float
    value: Any


_discovery: dict[str, _Cached] = {}
_jwks: dict[str, _Cached] = {}


def enabled(settings: Settings) -> dict[str, LoginProvider]:
    return settings.identity_providers()


def buttons(settings: Settings) -> list[tuple[str, str]]:
    """(id, label) for every provider people can use now, for the sign-in and sign-up pages."""
    return [(key, provider.label) for key, provider in enabled(settings).items()]


def provider(settings: Settings, key: str) -> LoginProvider:
    found = enabled(settings).get(key)
    if found is None:
        raise ProblemError(404, "not_found", "this sign-in provider is not available")
    return found


def redirect_uri(settings: Settings, key: str) -> str:
    return f"{settings.public_url.rstrip('/')}/signin/{key}/callback"


def _failed(detail: str) -> ProblemError:
    return ProblemError(502, "federation_failed", detail)


def _check_url(settings: Settings, url: str, what: str) -> str:
    parts = urlsplit(url)
    if parts.scheme == "https" or (settings.is_dev and parts.scheme == "http"):
        return url
    raise _failed(f"the provider's {what} is not an https URL")


async def _get_json(rt: Runtime, url: str, **kwargs: Any) -> Any:
    try:
        response = await rt.http.get(url, **kwargs)
    except httpx.HTTPError as exc:
        log.warning("federation.unreachable", url=url, error=str(exc))
        raise _failed("the sign-in provider could not be reached") from exc
    if response.status_code != 200:
        log.warning("federation.http_error", url=url, status=response.status_code)
        raise _failed("the sign-in provider answered with an error")
    try:
        return response.json()
    except ValueError as exc:
        raise _failed("the sign-in provider sent a malformed answer") from exc


async def endpoints(rt: Runtime, p: LoginProvider) -> Endpoints:
    """The provider's endpoints: from its discovery document (cached), or GitHub's fixed ones."""
    settings = rt.settings
    if p.kind == "github":
        if not (p.authorize_url and p.token_url and p.api_url):
            raise _failed("the GitHub provider is missing its endpoints")
        return Endpoints(
            _check_url(settings, p.authorize_url, "authorization endpoint"),
            _check_url(settings, p.token_url, "token endpoint"),
        )
    if not p.issuer:
        raise _failed("the provider has no issuer")
    issuer = p.issuer.rstrip("/")
    cached = _discovery.get(issuer)
    if cached is None or cached.expires < time.monotonic():
        url = _check_url(settings, f"{issuer}/.well-known/openid-configuration", "issuer")
        doc = await _get_json(rt, url, headers={"Accept": "application/json"})
        if not isinstance(doc, dict):
            raise _failed("the provider's discovery document is malformed")
        named = str(doc.get("issuer") or "").rstrip("/")
        # Microsoft's multi-tenant document names "{tenantid}"; the real issuer comes with each
        # id_token's tid claim and is checked there.
        if named != issuer and "{tenantid}" not in named and named not in p.issuer_aliases:
            raise _failed("the provider's discovery document names another issuer")
        offered = set(doc.get("id_token_signing_alg_values_supported") or ["RS256"])
        algorithms = frozenset(offered & SIGNING_ALGORITHMS)
        if not algorithms:
            raise _failed("the provider signs id_tokens with no algorithm Resana accepts")
        try:
            found = Endpoints(
                authorize_url=_check_url(
                    settings, p.authorize_url or doc["authorization_endpoint"], "authorization"
                ),
                token_url=_check_url(settings, p.token_url or doc["token_endpoint"], "token"),
                issuer=named,
                jwks_uri=_check_url(settings, doc["jwks_uri"], "key set"),
                userinfo_url=_check_url(settings, doc["userinfo_endpoint"], "userinfo")
                if doc.get("userinfo_endpoint")
                else None,
                algorithms=algorithms,
            )
        except KeyError as exc:
            raise _failed(f"the provider's discovery document has no {exc.args[0]}") from exc
        cached = _Cached(time.monotonic() + settings.login_discovery_seconds, found)
        _discovery[issuer] = cached
    value: Endpoints = cached.value
    return value


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


@dataclass(frozen=True, slots=True)
class Start:
    url: str
    cookie: str
    max_age: int


async def begin(rt: Runtime, key: str, *, next_url: str) -> Start:
    """The provider URL to send the browser to, and the sealed cookie that remembers this try."""
    p = provider(rt.settings, key)
    found = await endpoints(rt, p)
    max_age = rt.settings.login_state_minutes * 60
    state, nonce, verifier = random_token(24), random_token(24), random_token(48)
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": p.client_id,
        "redirect_uri": redirect_uri(rt.settings, key),
        "scope": " ".join(p.scopes),
        "state": state,
    }
    if p.kind == "oidc":
        params["nonce"] = nonce
    if p.pkce:
        params["code_challenge"] = _challenge(verifier)
        params["code_challenge_method"] = "S256"
    remembered = {
        "p": key,
        "s": state,
        "n": nonce,
        "v": verifier,
        "next": next_url,
        "exp": int(time.time()) + max_age,
    }
    sealed = seal(json.dumps(remembered), purpose=PURPOSE)
    joiner = "&" if urlsplit(found.authorize_url).query else "?"
    return Start(f"{found.authorize_url}{joiner}{urlencode(params)}", sealed, max_age)


@dataclass(frozen=True, slots=True)
class Attempt:
    provider: str
    nonce: str
    verifier: str
    next_url: str


def recall(cookie: str | None, *, key: str, state: str | None) -> Attempt:
    """The try this browser started, if the callback's state matches it and it has not expired."""
    expired = ProblemError(
        400, "federation_state", "this sign-in attempt expired or was started in another browser"
    )
    if not cookie or not state:
        raise expired
    try:
        remembered = json.loads(unseal(cookie, purpose=PURPOSE))
    except (CryptoError, ValueError) as exc:
        raise expired from exc
    if (
        remembered.get("p") != key
        or int(remembered.get("exp") or 0) < time.time()
        or not hmac.compare_digest(str(remembered.get("s") or ""), state)
    ):
        raise expired
    return Attempt(key, remembered["n"], remembered["v"], str(remembered.get("next") or ""))


def remembered_next(cookie: str | None) -> str:
    """Where the browser wanted to go, to keep it when a sign-in attempt fails."""
    try:
        return str(json.loads(unseal(cookie or "", purpose=PURPOSE)).get("next") or "")
    except CryptoError, ValueError, AttributeError:
        return ""


async def _redeem(
    rt: Runtime, key: str, p: LoginProvider, found: Endpoints, code: str, attempt: Attempt
) -> dict[str, Any]:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(rt.settings, key),
    }
    if p.pkce:
        form["code_verifier"] = attempt.verifier
    secret = p.client_secret.get_secret_value() if p.client_secret else ""
    headers = {"Accept": "application/json"}
    if p.token_auth == "client_secret_post":  # noqa: S105 - an auth method name
        form["client_id"] = p.client_id
        form["client_secret"] = secret
    else:
        # RFC 6749 section 2.3.1: both parts are form-encoded before Basic encoding.
        pair = f"{quote(p.client_id, safe='')}:{quote(secret, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    try:
        response = await rt.http.post(found.token_url, data=form, headers=headers)
    except httpx.HTTPError as exc:
        log.warning("federation.token_unreachable", provider=key, error=str(exc))
        raise _failed("the sign-in provider could not be reached") from exc
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code != 200 or not isinstance(body, dict) or "error" in body:
        error = body.get("error") if isinstance(body, dict) else None
        log.warning(
            "federation.token_refused", provider=key, status=response.status_code, error=error
        )
        raise _failed("the sign-in provider did not accept the sign-in")
    return body


async def _signing_key(rt: Runtime, jwks_uri: str, kid: str | None) -> jwt.PyJWK:
    for fresh in (False, True):
        cached = _jwks.get(jwks_uri)
        if fresh or cached is None or cached.expires < time.monotonic():
            data = await _get_json(rt, jwks_uri, headers={"Accept": "application/json"})
            try:
                keys = jwt.PyJWKSet.from_dict(data)
            except jwt.PyJWTError as exc:
                raise _failed("the provider's key set is malformed") from exc
            cached = _Cached(time.monotonic() + rt.settings.login_discovery_seconds, keys)
            _jwks[jwks_uri] = cached
        keyset: jwt.PyJWKSet = cached.value
        usable = [k for k in keyset.keys if k.public_key_use in (None, "sig")]
        if kid is None and len(usable) == 1:
            return usable[0]
        for candidate in usable:
            if candidate.key_id == kid:
                return candidate
    raise _failed("the id_token was signed with a key the provider does not publish")


def _truthy(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


async def _verify_id_token(
    rt: Runtime, p: LoginProvider, found: Endpoints, token: str, nonce: str
) -> dict[str, Any]:
    if not found.jwks_uri or not found.issuer:
        raise _failed("the provider has no key set")
    try:
        header = jwt.get_unverified_header(token)
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise _failed("the provider sent a malformed id_token") from exc
    algorithm = header.get("alg")
    if algorithm not in found.algorithms:
        raise _failed("the id_token is not signed with an accepted algorithm")
    issuers = {found.issuer, *p.issuer_aliases}
    if "{tenantid}" in found.issuer:
        tenant = unverified.get("tid")
        if not isinstance(tenant, str) or not tenant:
            raise _failed("the id_token names no tenant")
        issuers = {found.issuer.replace("{tenantid}", tenant), *p.issuer_aliases}
    key = await _signing_key(rt, found.jwks_uri, header.get("kid"))
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=[algorithm],
            audience=p.client_id,
            issuer=issuers,
            leeway=LEEWAY_SECONDS,
            options={"require": ["iss", "aud", "exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        log.warning("federation.id_token_rejected", issuer=found.issuer, reason=str(exc))
        raise _failed("the provider's id_token could not be verified") from exc
    audiences = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    if len(audiences) > 1 and claims.get("azp") != p.client_id:
        raise _failed("the id_token was issued to another client")
    if not hmac.compare_digest(str(claims.get("nonce") or ""), nonce):
        raise _failed("the id_token does not answer this sign-in attempt")
    return claims


def _display_name(claims: dict[str, Any], email: str | None) -> str:
    parts = [claims.get("given_name"), claims.get("family_name")]
    candidates = (
        claims.get("name"),
        " ".join(str(x) for x in parts if x),
        claims.get("preferred_username"),
        claims.get("login"),
        email.split("@")[0] if email else None,
    )
    for candidate in candidates:
        text = " ".join(str(candidate or "").split())[:160]
        if len(text) >= 2:
            return text
    return "Resana user"


async def _oidc_identity(
    rt: Runtime,
    key: str,
    p: LoginProvider,
    found: Endpoints,
    tokens: dict[str, Any],
    attempt: Attempt,
) -> Identity:
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str):
        raise _failed("the provider did not send an id_token")
    claims = await _verify_id_token(rt, p, found, id_token, attempt.nonce)
    access = tokens.get("access_token")
    if not claims.get("email") and found.userinfo_url and isinstance(access, str):
        info = await _get_json(
            rt,
            found.userinfo_url,
            headers={"Authorization": f"Bearer {access}", "Accept": "application/json"},
        )
        if isinstance(info, dict) and info.get("sub") == claims["sub"]:
            claims = {**info, **claims}
    email = normalize_email(str(claims.get("email") or "")) or None
    # Microsoft Entra reports a verified domain owner with xms_edov instead of email_verified.
    verified = bool(email) and (
        _truthy(claims.get("email_verified")) or _truthy(claims.get("xms_edov"))
    )
    profile = {k: claims[k] for k in PROFILE_CLAIMS if claims.get(k) not in (None, "")}
    return Identity(key, str(claims["sub"]), email, verified, _display_name(claims, email), profile)


async def _github_identity(
    rt: Runtime, key: str, p: LoginProvider, tokens: dict[str, Any]
) -> Identity:
    access = tokens.get("access_token")
    if not isinstance(access, str) or not p.api_url:
        raise _failed("GitHub did not send an access token")
    api = _check_url(rt.settings, p.api_url.rstrip("/"), "API")
    headers = {
        "Authorization": f"Bearer {access}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    account = await _get_json(rt, f"{api}/user", headers=headers)
    emails = await _get_json(rt, f"{api}/user/emails", headers=headers)
    if not isinstance(account, dict) or account.get("id") is None:
        raise _failed("GitHub did not describe the account")
    verified = (
        [e for e in emails if isinstance(e, dict) and e.get("verified")]
        if isinstance(emails, list)
        else []
    )
    chosen = next((e for e in verified if e.get("primary")), verified[0] if verified else None)
    email = normalize_email(str(chosen["email"])) if chosen else None
    claims = {**account, "picture": account.get("avatar_url")}
    profile = {k: claims[k] for k in PROFILE_CLAIMS if claims.get(k) not in (None, "")}
    return Identity(
        key, str(account["id"]), email, bool(email), _display_name(claims, email), profile
    )


async def identify(rt: Runtime, key: str, *, code: str, attempt: Attempt) -> Identity:
    """Redeem the provider's code and say who signed in, after checking every signature."""
    p = provider(rt.settings, key)
    found = await endpoints(rt, p)
    tokens = await _redeem(rt, key, p, found, code, attempt)
    if p.kind == "github":
        return await _github_identity(rt, key, p, tokens)
    return await _oidc_identity(rt, key, p, found, tokens, attempt)


async def complete(
    session: AsyncSession,
    rt: Runtime,
    key: str,
    *,
    cookie: str | None,
    state: str,
    code: str,
    error: str,
    locale: str,
) -> tuple[User, str]:
    """Finish the callback: check the state, redeem the code, verify who it is and link them.
    Returns the signed-in account and where the browser wanted to go."""
    provider(rt.settings, key)
    if error:
        raise ProblemError(400, "federation_denied", "sign-in was cancelled at the provider")
    attempt = recall(cookie, key=key, state=state)
    if not code:
        raise ProblemError(400, "federation_failed", "the provider sent no code")
    identity = await identify(rt, key, code=code, attempt=attempt)
    return await link(session, rt, identity, locale=locale), attempt.next_url


async def link(session: AsyncSession, rt: Runtime, identity: Identity, *, locale: str) -> User:
    """The Resana account for this provider account: linked before, matched by a verified
    e-mail, or new. An unverified Resana account with that e-mail is taken over by the person who
    proved the address: it becomes verified, loses its password and is signed out everywhere."""
    p = provider(rt.settings, identity.provider)
    now = datetime.now(UTC)
    row = await session.scalar(
        select(FederatedIdentity).where(
            FederatedIdentity.provider == identity.provider,
            FederatedIdentity.subject == identity.subject,
        )
    )
    if row is not None:
        user = await session.get(User, row.user_id)
        if user is None or user.disabled_at is not None:
            raise ProblemError(403, "account_disabled", "this account is disabled")
        row.email, row.email_verified = identity.email, identity.email_verified
        row.profile, row.last_login_at = identity.profile, now
        return user
    if not identity.email or not identity.email_verified:
        raise ProblemError(
            403,
            "federation_email_unverified",
            "the provider did not confirm an e-mail address for this account",
        )
    user = await accounts.user_by_email(session, identity.email)
    if user is not None and not p.link_by_email:
        raise ProblemError(
            409,
            "federation_link_required",
            "an account with this e-mail exists; sign in to it another way first",
        )
    if user is not None and user.disabled_at is not None:
        raise ProblemError(403, "account_disabled", "this account is disabled")
    if user is None:
        user = User(
            id=new_id("usr"),
            email=identity.email,
            email_verified_at=now,
            name=identity.name,
            password_hash=None,
            locale=locale,
            is_staff=identity.email in {e.lower() for e in rt.settings.staff_emails},
            profile={},
        )
        session.add(user)
        await session.flush()
        await outbox.emit(session, "core.user.created", key=user.id, data={"user_id": user.id})
    elif user.email_verified_at is None:
        user.email_verified_at = now
        user.password_hash = None
        user.failed_logins = 0
        user.locked_until = None
        await accounts.revoke_all_sessions(session, user.id)
        await outbox.emit(session, "core.user.created", key=user.id, data={"user_id": user.id})
    session.add(
        FederatedIdentity(
            id=new_id("fid"),
            user_id=user.id,
            provider=identity.provider,
            subject=identity.subject,
            email=identity.email,
            email_verified=identity.email_verified,
            profile=identity.profile,
            created_at=now,
            last_login_at=now,
        )
    )
    await session.flush()
    await _audit(session, user, identity, "user.identity_linked")
    return user


async def _audit(session: AsyncSession, user: User, identity: Identity, action: str) -> None:
    await audit.record(
        session,
        org_id=None,
        product="core",
        actor={"type": "user", "id": user.id},
        action=action,
        subject=user.id,
        meta={"provider": identity.provider},
    )


async def linked(session: AsyncSession, user_id: str) -> list[FederatedIdentity]:
    rows = await session.scalars(
        select(FederatedIdentity)
        .where(FederatedIdentity.user_id == user_id)
        .order_by(FederatedIdentity.created_at)
    )
    return list(rows)


async def unlink(session: AsyncSession, user: User, identity_id: str) -> None:
    row = await session.get(FederatedIdentity, identity_id)
    if row is None or row.user_id != user.id:
        raise ProblemError(404, "not_found", "linked account not found")
    await session.delete(row)
    await audit.record(
        session,
        org_id=None,
        product="core",
        actor={"type": "user", "id": user.id},
        action="user.identity_unlinked",
        subject=user.id,
        meta={"provider": row.provider},
    )
