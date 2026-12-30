"""Exercise the disposable owner's install receipt independently of the browser fixtures."""

from importlib import import_module
from pathlib import Path
from types import ModuleType

import httpx
import pytest


@pytest.fixture
def session_script(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    for var in ("E2E_CORE", "E2E_API", "E2E_MAILPIT", "BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    return import_module("core_session")


@pytest.mark.parametrize("status", [200, 201])
def test_owner_install_and_read_back(session_script: ModuleType, status: int) -> None:
    calls: list[tuple[str, str]] = []
    path = "/platform/v1/orgs/org_demo/products"
    item = {"org_id": "org_demo", "product": "vaght"}

    def installed(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.headers["authorization"] == "Bearer synthetic"
        if request.method == "PUT":
            return httpx.Response(status, json=item)
        return httpx.Response(200, json={"items": [item]})

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(installed)) as web:
        session_script.install_vaght(web, "org_demo", "synthetic")
    assert calls == [("PUT", path + "/vaght"), ("GET", path)]


@pytest.mark.parametrize(
    ("status", "product", "org", "listed"),
    [
        (403, "vaght", "org_demo", True),
        (201, "another_product", "org_demo", True),
        (201, "vaght", "another_org", True),
        (201, "vaght", "org_demo", False),
    ],
)
def test_owner_requires_a_confirmed_installation(
    session_script: ModuleType, status: int, product: str, org: str, listed: bool
) -> None:
    def mismatch(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(status, json={"org_id": org, "product": product})
        return httpx.Response(
            200, json={"items": [{"org_id": "org_demo", "product": "vaght"}] if listed else []}
        )

    with (
        httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(mismatch)) as web,
        pytest.raises(RuntimeError, match="installation"),
    ):
        session_script.install_vaght(web, "org_demo", "synthetic")
