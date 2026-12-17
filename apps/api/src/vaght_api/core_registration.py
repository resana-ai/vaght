"""Optional registration with Resana Core v2.

Core v2 learns about Vaght from ``deploy/resana/product.yaml`` (its clients, scopes, tool classes,
events, plans and quotas), loaded when Core starts. This module is only the alternative for a Core
that does not load files: with ``VAGHT_CORE_REGISTER=true`` the API PUTs the same manifest at
startup, in the background, retrying until Core answers. It is off by default and in
``VAGHT_PLATFORM_MODE=fake``.
"""

import os
import re
from pathlib import Path
from typing import Any

import anyio
import httpx
import structlog
import yaml

from vaght_api.settings import Settings

log = structlog.get_logger()

PRODUCT = "vaght"
_VAR = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def load_manifest(path: str | Path, env: dict[str, str] | None = None) -> dict[str, Any]:
    """``deploy/resana/product.yaml`` with ``${VAR:-default}`` filled in, as Core does."""
    source = os.environ if env is None else env
    text = Path(path).read_text(encoding="utf-8")
    expanded = _VAR.sub(lambda m: source.get(m.group(1)) or m.group(2) or "", text)
    manifest = yaml.safe_load(expanded)
    if not isinstance(manifest, dict) or manifest.get("id") != PRODUCT:
        raise RuntimeError(f"{path} is not Vaght's manifest")
    return manifest


async def register(settings: Settings, http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """PUT the manifest to Core v2 (``/platform/v1/products/vaght``): only for a Core that does not
    load the file itself. Needs ``core.products:write``, which the default manifest does not ask."""
    if settings.platform_token_url is None:
        raise RuntimeError("VAGHT_PLATFORM_TOKEN_URL is required to register with Core")
    manifest = load_manifest(settings.manifest_path)
    async with http or httpx.AsyncClient(timeout=settings.platform_timeout_seconds) as client:
        token = await client.post(
            str(settings.platform_token_url),
            data={"grant_type": "client_credentials", "scope": "platform"},
            auth=(settings.platform_client_id, settings.platform_client_secret.get_secret_value()),
        )
        token.raise_for_status()
        response = await client.put(
            f"{str(settings.platform_api_url).rstrip('/')}/products/{PRODUCT}",
            json=manifest,
            headers={"Authorization": f"Bearer {token.json()['access_token']}"},
        )
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        return body


async def register_until_done(
    settings: Settings, *, attempts: int = 40, delay: float = 2.0
) -> bool:
    for attempt in range(attempts):
        try:
            result = await register(settings)
        except (httpx.HTTPError, RuntimeError, KeyError, OSError, yaml.YAMLError) as exc:
            log.warning("core_registration_retry", attempt=attempt + 1, error=repr(exc)[:300])
            await anyio.sleep(min(delay * 2**attempt, 30.0))
            continue
        log.info("core_registered", product=PRODUCT, scopes=len(result.get("scopes", [])))
        return True
    log.error("core_registration_gave_up", product=PRODUCT)
    return False
