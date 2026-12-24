"""The token Core's gateway sends to a product's MCP server.

There is one path: RFC 8693 token exchange (:func:`resana_core.services.oauth.exchange`). The token
is for the product only (``aud``), names the person (``sub``) and the organization, carries the
person's scopes for that product (else the product's agent scopes) and says Core acts for a run or
an agent (``act = {sub: resana-core, run, agent}``).
"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.runtime import Runtime
from resana_core.services import oauth


async def delegated_token(
    session: AsyncSession,
    rt: Runtime,
    *,
    subject: dict[str, Any],
    product: str,
    run_id: str | None,
    agent: str | None,
    scope: str | None = None,
) -> str:
    return await oauth.exchange(
        session,
        rt,
        subject=subject,
        audience=product,
        scope=scope,
        actor={"run": run_id, "agent": agent},
    )
