"""One product's service client gets a short token for another product's API.

Only the target's scopes that its manifest accepts from the caller's product (`accepts_from`)
are granted, and only when the caller's client lists them. `aud` is the target product and not
Core. The target checks the token the way the contract tells products to: JWKS signature, issuer,
its own audience, expiry and scope."""

from typing import Any

import httpx
import jwt
from harness import INTERNAL, Core
from sqlalchemy import select

from resana_core.models import Product

V1 = "/platform/v1"


async def _token(core: Core, client_id: str, **form: str) -> httpx.Response:
    data = {"grant_type": "client_credentials", **form}
    response = await core.http.post(
        "/oauth/token", data=data, auth=(client_id, f"{client_id}-dev-secret")
    )
    if response.status_code == 401:
        response = await core.http.post("/oauth/token", data=data, auth=(client_id, INTERNAL))
    return response


async def _as_product(core: Core, token: str, product: str, needs: str) -> dict[str, Any]:
    """What a product API does with a bearer token (docs/contract.md, Conventions)."""
    jwks = jwt.PyJWKSet.from_dict((await core.http.get("/.well-known/jwks.json")).json())
    key = jwks[jwt.get_unverified_header(token)["kid"]]
    claims = jwt.decode(
        token, key.key, algorithms=["RS256"], issuer=core.base_url, audience=product
    )
    assert needs in str(claims["scope"]).split(), claims["scope"]
    return dict(claims)


async def test_fori_gets_a_kadr_token_that_kadr_accepts(core: Core) -> None:
    issued = await _token(core, "fori-api", scope="kadr.transfers:write", audience="kadr")
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["scope"] == "kadr.transfers:write"
    assert body["expires_in"] == core.rt.settings.cross_product_token_ttl

    claims = await _as_product(core, body["access_token"], "kadr", "kadr.transfers:write")
    assert claims["aud"] == ["kadr"]
    assert claims["azp"] == claims["client_id"] == "fori-api"
    assert claims["product"] == "fori"
    assert claims["token_type"] == "service"
    assert claims["exp"] - claims["iat"] == core.rt.settings.cross_product_token_ttl

    # Kadr's token is not a Core token: the Platform API refuses it.
    refused = await core.http.get(
        f"{V1}/products", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert refused.status_code == 401, refused.text

    # RFC 8707: the same token named by Kadr's API base URL carries that URL too.
    async with core.rt.sessionmaker() as session:
        api_url = await session.scalar(select(Product.api_url).where(Product.id == "kadr"))
    assert api_url
    by_resource = await _token(core, "fori-api", scope="kadr.transfers:write", resource=api_url)
    assert by_resource.status_code == 200, by_resource.text
    claims = await _as_product(
        core, by_resource.json()["access_token"], "kadr", "kadr.transfers:write"
    )
    assert claims["aud"] == ["kadr", api_url.rstrip("/")]

    # Moaref reads Fori's hires the same way.
    hires = await _token(core, "moaref-api", scope="fori.hires:read", audience="fori")
    assert hires.status_code == 200, hires.text
    await _as_product(core, hires.json()["access_token"], "fori", "fori.hires:read")


async def test_scopes_the_target_does_not_accept_are_refused(core: Core) -> None:
    # Kadr accepts kadr.transfers:write from Fori only.
    pazira = await _token(core, "pazira-api", scope="kadr.transfers:write", audience="kadr")
    assert pazira.status_code == 400, pazira.text
    assert pazira.json()["error"] == "invalid_scope"
    # Fori may not ask for Kadr scopes Kadr does not accept from it.
    jobs = await _token(core, "fori-api", scope="kadr.jobs:read", audience="kadr")
    assert jobs.status_code == 400
    assert jobs.json()["error"] == "invalid_scope"
    # A Fori client that does not list the scope itself does not get it either.
    bot = await _token(core, "fori-bot", scope="kadr.transfers:write", audience="kadr")
    assert bot.status_code == 400
    assert bot.json()["error"] == "invalid_scope"
    # One product per token.
    both = await _token(
        core, "fori-api", scope="kadr.transfers:write fori.hires:read pazira.new_hires:read"
    )
    assert both.status_code == 400
    assert both.json()["error"] == "invalid_target"

    # Fori's own tokens stay as they were and never carry the Kadr scope.
    own = await _token(core, "fori-api")
    assert own.status_code == 200, own.text
    assert "kadr.transfers:write" not in own.json()["scope"].split()
    claims = jwt.decode(own.json()["access_token"], options={"verify_signature": False})
    assert "kadr" not in claims["aud"]
