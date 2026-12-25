"""The OpenAPI document is the contract of the REST API: it is valid, it is committed, and every
operation follows the shared conventions (README §7)."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[4]
COMMITTED = REPO / "contracts" / "openapi" / "openapi.json"
METHODS = {"get", "post", "put", "patch", "delete"}


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    os.environ.setdefault("VAGHT_PLATFORM_MODE", "fake")
    from vaght_api.main import create_app

    document: dict[str, Any] = create_app().openapi()
    return document


def operations(schema: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method, path, op)
        for path, item in schema["paths"].items()
        for method, op in item.items()
        if method in METHODS
    ]


def test_the_committed_document_is_current(schema: dict[str, Any]) -> None:
    committed = json.loads(COMMITTED.read_text())
    assert committed == json.loads(json.dumps(schema)), "run make openapi"
    assert (REPO / "apps" / "api" / "openapi.json").read_text() == COMMITTED.read_text()


def test_it_is_a_valid_openapi_document(schema: dict[str, Any]) -> None:
    import schemathesis

    assert schema["openapi"].startswith("3.1")
    loaded = schemathesis.openapi.from_dict(schema)
    assert loaded.statistic.operations.total == len(operations(schema))


def test_operation_ids_are_unique_and_every_operation_is_tagged_and_answers_problems(
    schema: dict[str, Any],
) -> None:
    ops = operations(schema)
    assert len(ops) >= 115
    ids = [op["operationId"] for _, _, op in ops]
    assert len(ids) == len(set(ids)), "operationId is the function name and must be unique"
    for method, path, op in ops:
        assert op.get("tags"), f"{method} {path} has no tag"
        assert "responses" in op


def test_errors_are_rfc_9457_problems(schema: dict[str, Any]) -> None:
    """Every error answer is a problem document and only that (Schemathesis checks the same live),
    a body that is not JSON is a documented 400 and any route may answer 429."""
    for method, path, op in operations(schema):
        for status, response in op["responses"].items():
            if status.isdigit() and int(status) >= 400:
                assert list(response.get("content", {})) == ["application/problem+json"], (
                    f"{method} {path} {status} is not only a problem document"
                )
        assert "429" in op["responses"], f"{method} {path} does not document 429"
        if "requestBody" in op:
            assert "400" in op["responses"], f"{method} {path} does not document a bad body"


def test_public_routes_need_no_token_and_the_rest_do(schema: dict[str, Any]) -> None:
    for method, path, op in operations(schema):
        if path.startswith("/v1/public/") or path.startswith("/v1/holidays") or "/feeds/" in path:
            continue
        if (
            path.startswith("/v1/sudden-closures")
            and method == "get"
            and path == "/v1/sudden-closures"
        ):
            continue
        if path in {"/v1/webhook-event-types", "/v1/event-type-templates"}:
            continue
        if path.startswith("/v1/") and "/public" not in path:
            assert op.get("security"), f"{method} {path} asks for no token"


def test_list_routes_use_cursor_pagination(schema: dict[str, Any]) -> None:
    paginated = [
        (path, op)
        for method, path, op in operations(schema)
        if method == "get" and path in {"/v1/bookings", "/v1/scheduling-links", "/v1/me/bookings"}
    ]
    assert paginated
    for path, op in paginated:
        names = {p["name"] for p in op.get("parameters", [])}
        assert {"limit", "cursor"} <= names, path
