import json
import time

import pytest
from pydantic import SecretStr, ValidationError

from resana_core.crypto import seal
from resana_core.errors import ProblemError
from resana_core.services import federation
from resana_core.settings import Settings

KEY = SecretStr("k" * 40)


def _settings(**values: object) -> Settings:
    return Settings(env="test", secret_key=KEY, _env_file=None, **values)  # type: ignore[arg-type]


def test_presets_are_offered_only_when_their_credentials_are_set() -> None:
    assert _settings().identity_providers() == {}
    assert federation.buttons(_settings(google_client_id="id")) == []
    found = _settings(
        google_client_id="g",
        google_client_secret=SecretStr("gs"),
        microsoft_client_id="m",
        microsoft_client_secret=SecretStr("ms"),
        microsoft_tenant="organizations",
        github_client_id="h",
        github_client_secret=SecretStr("hs"),
        linkedin_client_id="l",
        linkedin_client_secret=SecretStr("ls"),
    ).identity_providers()
    assert list(found) == ["google", "microsoft", "github", "linkedin"]
    google, microsoft, github, linkedin = found.values()
    assert google.issuer == "https://accounts.google.com"
    assert "accounts.google.com" in google.issuer_aliases
    assert google.pkce
    assert google.kind == "oidc"
    assert microsoft.issuer == "https://login.microsoftonline.com/organizations/v2.0"
    assert github.kind == "github"
    assert github.token_auth == "client_secret_post"
    assert set(github.scopes) == {"read:user", "user:email"}
    assert linkedin.token_auth == "client_secret_post"
    assert linkedin.pkce is False


def test_any_openid_provider_can_be_added_and_bad_ids_are_refused() -> None:
    custom = {"acme-sso": {"label": "Acme", "client_id": "c", "issuer": "https://sso.acme.test"}}
    settings = _settings(login_providers=custom)
    assert federation.buttons(settings) == [("acme-sso", "Acme")]
    assert federation.redirect_uri(settings, "acme-sso").endswith("/signin/acme-sso/callback")
    with pytest.raises(ProblemError) as missing:
        federation.provider(settings, "google")
    assert missing.value.status == 404
    for bad in ("code", "Acme", "a", "has space"):
        with pytest.raises(ValidationError):
            _settings(login_providers={bad: custom["acme-sso"]})
    with pytest.raises(ValidationError, match="needs an issuer"):
        _settings(login_providers={"acme": {"label": "Acme", "client_id": "c"}})
    with pytest.raises(ValidationError, match="authorize, token and API"):
        _settings(login_providers={"gh": {"kind": "github", "label": "GH", "client_id": "c"}})


def _cookie(**overrides: object) -> str:
    remembered = {
        "p": "acme",
        "s": "state-1",
        "n": "nonce-1",
        "v": "verifier-1",
        "next": "/oauth/authorize?client_id=x",
        "exp": int(time.time()) + 60,
        **overrides,
    }
    return seal(json.dumps(remembered), purpose=federation.PURPOSE)


def test_the_callback_must_match_the_attempt_this_browser_started() -> None:
    attempt = federation.recall(_cookie(), key="acme", state="state-1")
    assert (attempt.nonce, attempt.verifier) == ("nonce-1", "verifier-1")
    assert attempt.next_url == "/oauth/authorize?client_id=x"
    refused = [
        (None, "acme", "state-1"),
        (_cookie(), "acme", "state-2"),
        (_cookie(), "other", "state-1"),
        (_cookie(exp=int(time.time()) - 1), "acme", "state-1"),
        (seal(json.dumps({"p": "acme", "s": "state-1"}), purpose="vault"), "acme", "state-1"),
        ("v1.not-sealed", "acme", "state-1"),
    ]
    for cookie, key, state in refused:
        with pytest.raises(ProblemError) as problem:
            federation.recall(cookie, key=key, state=state)
        assert problem.value.code == "federation_state"
    assert federation.remembered_next(_cookie()) == "/oauth/authorize?client_id=x"
    assert federation.remembered_next("garbage") == ""
    assert federation.remembered_next(None) == ""
