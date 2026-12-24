"""Core's published event contracts, at the URLs their ``$id`` names."""

from typing import Annotated

from fastapi import APIRouter, Path
from fastapi.responses import Response

from resana_core.errors import not_found
from resana_core.tools.check_event_contracts import CORE_DIR

router = APIRouter(tags=["contracts"])


@router.get("/contracts/events/{name}", include_in_schema=False)
async def event_contract(
    name: Annotated[str, Path(pattern=r"^[a-z0-9_.-]+\.json$", max_length=120)],
) -> Response:
    """One of Core's contracts, for a product to copy into its ``contracts/events/consumed/``."""
    path = CORE_DIR / name
    if path.parent != CORE_DIR or not path.is_file():
        raise not_found("contract")
    return Response(
        path.read_bytes(),
        media_type="application/schema+json",
        headers={"Cache-Control": "public, max-age=300"},
    )
