"""The per-destination code limit comes from settings (CORE_OTP_PER_DESTINATION per
CORE_OTP_WINDOW_SECONDS) and answers 429 with Retry-After once it is reached."""

import secrets

import pytest
from harness import Core, service

V1 = "/platform/v1"


async def test_codes_per_destination_follow_the_settings(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core.rt.settings, "otp_per_destination", 2)
    monkeypatch.setattr(core.rt.settings, "otp_window_seconds", 120)
    fori = await service(core, "fori-api")
    destination = f"otp-{secrets.token_hex(4)}@example.org"
    body = {"destination": destination, "purpose": "apply", "locale": "en"}

    for _ in range(2):
        sent = await core.http.post(f"{V1}/otp", json=body, headers=fori)
        assert sent.status_code == 201, sent.text
    refused = await core.http.post(f"{V1}/otp", json=body, headers=fori)
    assert refused.status_code == 429, refused.text
    assert refused.json()["type"].endswith("rate_limited")
    assert 0 < int(refused.headers["Retry-After"]) <= 120

    other = {**body, "destination": f"otp-{secrets.token_hex(4)}@example.org"}
    assert (await core.http.post(f"{V1}/otp", json=other, headers=fori)).status_code == 201
