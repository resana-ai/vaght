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


@pytest.mark.parametrize(
    ("first", "next_month", "outcome"),
    [(4, 0, "ready"), (1, 5, "next"), (0, 3, "Not enough"), (-1, 0, "503"), (-2, 0, "match")],
)
def test_guest_dates_through_the_public_proxy(
    session_script: ModuleType, first: int, next_month: int, outcome: str
) -> None:
    live = import_module("live_check")
    months: list[str] = []

    def dates(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        assert request.method == "GET" and request.url.path == "/api/v/event-types/evt_demo/days"
        assert request.url.params["tz"] == "Europe/Berlin"
        assert request.url.params["cal"] == "gregorian"
        assert request.url.params["duration_min"] == "60"
        months.append(request.url.params["month"])
        if first == -1:
            return httpx.Response(503)
        count = first if len(months) == 1 else next_month
        return httpx.Response(
            200,
            json={
                "event_type_id": "evt_other" if first == -2 else "evt_demo",
                "tz": "Europe/Berlin",
                "days": [{"slots": 0}] + [{"slots": 5}] * count,
            },
        )

    with httpx.Client(base_url=session_script.WEB, transport=httpx.MockTransport(dates)) as guest:
        if outcome in {"ready", "next"}:
            live.guest_availability(guest, "evt_demo")
        else:
            with pytest.raises(RuntimeError, match=outcome):
                live.guest_availability(guest, "evt_demo")
    assert len(months) == len(set(months)) == (2 if first in {0, 1} else 1)
