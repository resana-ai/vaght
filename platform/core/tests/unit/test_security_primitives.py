import time

import pytest

from resana_core.crypto import (
    CryptoError,
    contact_hash,
    numeric_code,
    seal,
    sign_url_params,
    unseal,
    verify_url_params,
)
from resana_core.passwords import hash_password, needs_rehash, verify_password, weakness
from resana_core.services.webhooks import signature


def test_sealed_values_round_trip_and_bind_their_context() -> None:
    token = seal("bot-token-123", purpose="vault", context="conn_1")
    assert token.startswith("v1.")
    assert "bot-token-123" not in token
    assert unseal(token, purpose="vault", context="conn_1") == "bot-token-123"
    with pytest.raises(CryptoError):
        unseal(token, purpose="vault", context="conn_2")
    with pytest.raises(CryptoError):
        unseal(token, purpose="signing-keys", context="conn_1")
    assert seal("same", context="x") != seal("same", context="x")


def test_signed_urls_expire_and_cannot_be_reused_for_other_files() -> None:
    params = sign_url_params("get:fil_1", 60, purpose="file-url")
    assert verify_url_params("get:fil_1", params["exp"], params["sig"], purpose="file-url")
    assert not verify_url_params("get:fil_2", params["exp"], params["sig"], purpose="file-url")
    assert not verify_url_params("put:fil_1", params["exp"], params["sig"], purpose="file-url")
    stale = str(int(time.time()) - 1)
    assert not verify_url_params("get:fil_1", stale, params["sig"], purpose="file-url")
    assert not verify_url_params("get:fil_1", "soon", params["sig"], purpose="file-url")


def test_contact_hash_is_stable_and_case_insensitive() -> None:
    assert contact_hash("Sara@Example.com ") == contact_hash("sara@example.com")
    assert contact_hash("sara@example.com") != contact_hash("ali@example.com")


def test_numeric_codes_have_fixed_width() -> None:
    codes = {numeric_code() for _ in range(200)}
    assert all(len(c) == 6 and c.isdigit() for c in codes)
    assert len(codes) > 150


def test_passwords_use_argon2id() -> None:
    stored = hash_password("correct horse battery")
    assert stored.startswith("$argon2id$")
    assert verify_password(stored, "correct horse battery")
    assert not verify_password(stored, "correct horse battery!")
    assert not verify_password(None, "anything")
    assert not needs_rehash(stored)


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("short", "too_short"),
        ("aaaaaaaaaaaa", "too_simple"),
        ("negar.ahmadi-2026", "contains_email"),
        ("my-Rostami-pass", "contains_name"),
        ("x" * 300, "too_long"),
        ("طلوع آفتاب در کویر", None),
    ],
)
def test_password_weakness(password: str, reason: str | None) -> None:
    assert weakness(password, email="negar.ahmadi@diginow.example", name="نگار Rostami") == reason


def test_webhook_signature_covers_timestamp_and_body() -> None:
    first = signature("whsec_1", 1_790_000_000, b'{"a":1}')
    assert first.startswith("t=1790000000,v1=")
    assert first != signature("whsec_1", 1_790_000_001, b'{"a":1}')
    assert first != signature("whsec_1", 1_790_000_000, b'{"a":2}')
    assert first != signature("whsec_2", 1_790_000_000, b'{"a":1}')
