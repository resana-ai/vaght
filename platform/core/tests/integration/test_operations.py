"""What operators rely on, on the running Core: probes, request metrics labelled by route template,
and the metrics token."""

import secrets

import pytest
from harness import Core, new_org, sign_up
from pydantic import SecretStr

pytestmark = pytest.mark.integration


async def test_probes_and_request_metrics(core: Core, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await core.http.get("/livez")).json() == {"status": "ok"}
    assert (await core.http.get("/readyz")).status_code == 200

    person = await sign_up(core, "Metrics Reader")
    org = await new_org(core, person, "Metrics Org")
    assert (
        await core.http.get(f"/platform/v1/orgs/{org}", headers=person.auth())
    ).status_code == 200
    assert (await core.http.get(f"/no-such-page-{secrets.token_hex(3)}")).status_code == 404

    text = (await core.http.get("/metrics")).text
    assert (
        'core_http_requests_total{method="GET",route="/platform/v1/orgs/{org_id}",status="200"}'
        in text
    )
    assert 'route="unmatched",status="404"' in text
    assert org not in text, "ids never become label values"
    assert 'route="/readyz"' not in text

    token = secrets.token_urlsafe(24)
    monkeypatch.setattr(core.rt.settings, "metrics_token", SecretStr(token))
    refused = await core.http.get("/metrics")
    assert refused.status_code == 401
    assert (
        await core.http.get("/metrics", headers={"Authorization": "Bearer wrong"})
    ).status_code == 401
    allowed = await core.http.get("/metrics", headers={"Authorization": f"Bearer {token}"})
    assert allowed.status_code == 200
    assert "core_http_request_duration_seconds_bucket" in allowed.text
