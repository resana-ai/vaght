"""Bound metric labels without constructing the API documentation on first use."""

from fastapi import APIRouter, FastAPI

from vaght_api.observability import RouteTemplates


def test_labels_resolve_nested_paths_and_skip_private_routes() -> None:
    app = FastAPI()
    parent = APIRouter(prefix="/v1")
    child = APIRouter(prefix="/things")

    @child.get("/{item_id}")
    async def read(item_id: str) -> str:
        return item_id

    @child.get("/export.csv")
    async def export() -> str:
        return "csv"

    @parent.get("/secret/{key}", include_in_schema=False)
    async def secret(key: str) -> str:
        return key

    parent.include_router(child)
    app.include_router(parent)
    labels = RouteTemplates(app)
    assert labels.match("/v1/things/export.csv") == "/v1/things/export.csv"
    assert labels.match("/v1/things/exportXcsv") == "/v1/things/{item_id}"
    assert labels.match("/v1/things/person/") == "/v1/things/{item_id}"
    assert labels.match("/v1/secret/sensitive") == "unmatched"
    assert labels.match("/unknown") == "unmatched"
    assert app.openapi_schema is None
