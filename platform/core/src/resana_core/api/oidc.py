import base64
from typing import Annotated, Any
from urllib.parse import parse_qsl, unquote, urlencode

import jwt
from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.deps import Db, Rt
from resana_core.errors import ProblemError
from resana_core.models import OAuthClient, User
from resana_core.runtime import Runtime
from resana_core.services import accounts, oauth
from resana_core.services.oauth import BASE_SCOPES, OAuthError
from resana_core.web.core import Visit, check_csrf, clear_session_cookie, redirect, render

router = APIRouter(tags=["oidc"])


def _metadata(issuer: str, scopes: list[str]) -> dict[str, Any]:
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth/authorize",
        "token_endpoint": f"{issuer}/oauth/token",
        "userinfo_endpoint": f"{issuer}/oauth/userinfo",
        "jwks_uri": f"{issuer}/.well-known/jwks.json",
        "registration_endpoint": f"{issuer}/oauth/register",
        "revocation_endpoint": f"{issuer}/oauth/revoke",
        "introspection_endpoint": f"{issuer}/oauth/introspect",
        "introspection_endpoint_auth_methods_supported": [
            "client_secret_basic",
            "client_secret_post",
        ],
        "end_session_endpoint": f"{issuer}/oauth/logout",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": [
            "authorization_code",
            "refresh_token",
            "client_credentials",
            "urn:ietf:params:oauth:grant-type:token-exchange",
        ],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [
            "client_secret_basic",
            "client_secret_post",
            "none",
        ],
        "id_token_signing_alg_values_supported": ["RS256"],
        "subject_types_supported": ["public"],
        "scopes_supported": [*BASE_SCOPES, *scopes],
        "claims_supported": [
            "sub",
            "name",
            "email",
            "email_verified",
            "locale",
            "orgs",
            "phone_number",
        ],
        "ui_locales_supported": ["en", "fa"],
        "service_documentation": f"{issuer}/docs",
    }


@router.get("/.well-known/openid-configuration")
@router.get("/.well-known/oauth-authorization-server")
async def discovery(rt: Rt, session: Db) -> dict[str, Any]:
    return _metadata(rt.settings.issuer.rstrip("/"), sorted(await oauth.known_scopes(session)))


@router.get("/.well-known/jwks.json")
@router.get("/oauth/jwks")
async def jwks(rt: Rt) -> JSONResponse:
    return JSONResponse(await rt.keys.jwks(), headers={"Cache-Control": "public, max-age=300"})


def _redirect_error(uri: str, state: str, error: str, description: str) -> RedirectResponse:
    query = urlencode({"error": error, "error_description": description, "state": state})
    return RedirectResponse(f"{uri}{'&' if '?' in uri else '?'}{query}", status_code=303)


@router.get("/oauth/authorize", response_model=None)
async def authorize(v: Visit) -> Response:
    params = {k: str(val) for k, val in v.request.query_params.items()}
    try:
        request = await oauth.parse_authorize(v.session, params)
    except OAuthError as exc:
        return render(
            v, "error.html", status=400, title=v.t("errors.oauth_title"), message=exc.description
        )
    try:
        request.resource = await oauth.check_resource(v.session, v.rt, request.resource)
    except OAuthError as exc:
        return _redirect_error(request.redirect_uri, request.state, exc.error, exc.description)
    if v.user is None or v.browser is None or request.prompt == "login":
        if request.prompt == "none":
            return _redirect_error(
                request.redirect_uri, request.state, "login_required", "the user is not signed in"
            )
        target = (
            f"/oauth/authorize?{urlencode({k: val for k, val in params.items() if k != 'prompt'})}"
        )
        hint = (
            f"&email={request.login_hint}"
            if request.login_hint and "@" in request.login_hint
            else ""
        )
        return redirect(v, f"/signin?{urlencode({'next': target})}{hint}")
    if await oauth.needs_consent(v.session, v.me, request):
        if request.prompt == "none":
            return _redirect_error(
                request.redirect_uri, request.state, "consent_required", "consent is required"
            )
        catalog = await oauth.known_scopes(v.session)
        # the consent form's answer redirects to this request's redirect_uri, and only there
        v.allow_form_target(request.redirect_uri)
        return render(
            v,
            "consent.html",
            client=request.client,
            scopes=[s for s in request.scopes if s not in ("openid",)],
            catalog=catalog,
            query=urlencode(params),
            agent=request.client.kind in ("agent", "public"),
        )
    code = await oauth.issue_code(
        v.session, v.me, request, session_id=v.current.id, auth_time=v.browser.created_at
    )
    query = urlencode(
        {"code": code, "state": request.state, "iss": v.rt.settings.issuer.rstrip("/")}
    )
    return redirect(
        v, f"{request.redirect_uri}{'&' if '?' in request.redirect_uri else '?'}{query}"
    )


@router.post("/oauth/consent", response_model=None)
async def consent(
    v: Visit,
    query: Annotated[str, Form()],
    decision: Annotated[str, Form()],
    csrf: Annotated[str, Form()],
) -> Response:
    check_csrf(v, csrf)
    params = dict(parse_qsl(query, keep_blank_values=True))
    try:
        request = await oauth.parse_authorize(v.session, params)
    except OAuthError as exc:
        return render(
            v, "error.html", status=400, title=v.t("errors.oauth_title"), message=exc.description
        )
    try:
        request.resource = await oauth.check_resource(v.session, v.rt, request.resource)
    except OAuthError as exc:
        return _redirect_error(request.redirect_uri, request.state, exc.error, exc.description)
    if v.user is None or v.browser is None:
        return redirect(v, f"/signin?{urlencode({'next': f'/oauth/authorize?{query}'})}")
    if decision != "allow":
        return _redirect_error(
            request.redirect_uri, request.state, "access_denied", "the user denied access"
        )
    await oauth.grant_consent(v.session, v.me, request.client, request.scopes)
    code = await oauth.issue_code(
        v.session, v.me, request, session_id=v.current.id, auth_time=v.browser.created_at
    )
    query_out = urlencode(
        {"code": code, "state": request.state, "iss": v.rt.settings.issuer.rstrip("/")}
    )
    return redirect(
        v, f"{request.redirect_uri}{'&' if '?' in request.redirect_uri else '?'}{query_out}"
    )


def _client_credentials(request: Request, form: dict[str, str]) -> tuple[str, str | None]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            raw = base64.b64decode(header[6:]).decode()
        except (ValueError, UnicodeDecodeError) as exc:
            raise OAuthError("invalid_client", "malformed basic credentials", 401) from exc
        client_id, _, secret = raw.partition(":")
        return unquote(client_id), unquote(secret)
    return form.get("client_id", ""), form.get("client_secret") or None


def _oauth_error(exc: OAuthError) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if exc.status == 401:
        headers["WWW-Authenticate"] = 'Basic realm="resana"'
    return JSONResponse(
        {"error": exc.error, "error_description": exc.description},
        status_code=exc.status,
        headers=headers,
    )


async def _grant(
    request: Request, rt: Runtime, session: AsyncSession, form: dict[str, str]
) -> dict[str, Any] | JSONResponse:
    client_id, secret = _client_credentials(request, form)
    allowed, retry = await rt.limiter.hit(f"token:{client_id}", limit=600, window_seconds=60)
    if not allowed:
        return JSONResponse(
            {"error": "slow_down"}, status_code=429, headers={"Retry-After": str(retry)}
        )
    client = await oauth.authenticate_client(session, client_id=client_id, secret=secret)
    grant = form.get("grant_type", "")
    if grant == "authorization_code":
        return await oauth.exchange_code(
            session,
            rt,
            client,
            code=form.get("code", ""),
            redirect_uri=form.get("redirect_uri", ""),
            verifier=form.get("code_verifier"),
            resource=form.get("resource"),
        )
    if grant == "refresh_token":
        return await oauth.refresh(
            session,
            rt,
            client,
            token=form.get("refresh_token", ""),
            scope=form.get("scope"),
            resource=form.get("resource"),
        )
    if grant == "client_credentials":
        return await oauth.client_credentials(
            session,
            rt,
            client,
            scope=form.get("scope"),
            audience=form.get("audience") or None,
            resource=form.get("resource"),
        )
    if grant == oauth.TOKEN_EXCHANGE:
        return await oauth.exchange_grant(session, rt, client, form)
    raise OAuthError("unsupported_grant_type", f"grant type {grant!r} is not supported")


@router.post("/oauth/token")
async def token(request: Request, rt: Rt, session: Db) -> JSONResponse:
    form = {k: str(v) for k, v in (await request.form()).items()}
    try:
        body = await _grant(request, rt, session, form)
    except OAuthError as exc:
        await session.commit()
        return _oauth_error(exc)
    if isinstance(body, JSONResponse):
        return body
    return JSONResponse(body, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@router.post("/oauth/revoke")
async def revoke(request: Request, session: Db) -> Response:
    form = {k: str(v) for k, v in (await request.form()).items()}
    try:
        client_id, secret = _client_credentials(request, form)
        client = await oauth.authenticate_client(session, client_id=client_id, secret=secret)
    except OAuthError as exc:
        return _oauth_error(exc)
    await oauth.revoke_token(session, client, form.get("token", ""))
    return Response(status_code=200)


@router.post("/oauth/introspect")
async def introspect(request: Request, rt: Rt, session: Db) -> JSONResponse:
    """RFC 7662 token introspection, for registered confidential clients."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    try:
        client_id, secret = _client_credentials(request, form)
        client = await oauth.authenticate_client(session, client_id=client_id, secret=secret)
        body = await oauth.introspect(
            session, rt, client, form.get("token", ""), form.get("token_type_hint")
        )
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(body, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@router.get("/oauth/userinfo")
@router.post("/oauth/userinfo")
async def userinfo(request: Request, rt: Rt, session: Db) -> dict[str, Any]:
    header = request.headers.get("authorization", "")
    try:
        claims = await rt.keys.verify(header.removeprefix("Bearer ").strip())
    except jwt.PyJWTError as exc:
        raise ProblemError(401, "invalid_token", "the access token is invalid or expired") from exc
    user = await session.get(User, str(claims.get("sub")))
    if user is None or user.disabled_at is not None or user.erased_at is not None:
        raise ProblemError(401, "invalid_token", "the account is not available")
    return await oauth.userinfo(session, user)


@router.post("/oauth/register", status_code=201)
async def register(request: Request, rt: Rt, session: Db) -> JSONResponse:
    allowed, retry = await rt.limiter.hit(
        f"dcr:{request.client.host if request.client else ''}", limit=20, window_seconds=3600
    )
    if not allowed:
        return JSONResponse(
            {"error": "slow_down"}, status_code=429, headers={"Retry-After": str(retry)}
        )
    try:
        metadata = await request.json()
    except ValueError:
        return JSONResponse(
            {"error": "invalid_client_metadata", "error_description": "body must be JSON"},
            status_code=400,
        )
    try:
        body = await oauth.register_dynamic(
            session, rt, metadata if isinstance(metadata, dict) else {}
        )
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(body, status_code=201, headers={"Cache-Control": "no-store"})


@router.get("/oauth/logout", response_model=None)
async def logout(
    v: Visit,
    post_logout_redirect_uri: str | None = None,
    client_id: str | None = None,
    state: str | None = None,
) -> Response:
    target = "/signin"
    if post_logout_redirect_uri:
        client = await v.session.get(OAuthClient, client_id) if client_id else None
        candidates = []
        if client is not None:
            candidates = [*client.post_logout_redirect_uris, *client.redirect_uris]
        else:
            for row in (
                await v.session.scalars(
                    select(OAuthClient).where(OAuthClient.first_party.is_(True))
                )
            ).all():
                candidates.extend(row.post_logout_redirect_uris)
        if post_logout_redirect_uri in candidates:
            target = post_logout_redirect_uri + (
                f"{'&' if '?' in post_logout_redirect_uri else '?'}state={state}" if state else ""
            )
    if v.browser is not None and v.user is not None:
        await accounts.revoke_session(v.session, v.current.id, user_id=v.me.id)
    response = redirect(v, target)
    clear_session_cookie(v, response)
    return response
