"""The API does not start in production with a secret from the development files."""

import pytest

from vaght_api.settings import Settings

BASE = {
    "platform_mode": "http",
    "database_url": "postgresql+asyncpg://u:p@db/x",
    "oidc_issuer": "https://core.test",
    "oidc_jwks_url": "https://core.test/jwks",
}


@pytest.mark.parametrize("env", ["staging", "prod"])
@pytest.mark.parametrize("field", ["secret_key", "platform_client_secret"])
@pytest.mark.parametrize(
    "value", ["dev-only-" * 5, "change-me-" * 5, "a-long-client-name-of-the-api-dev-secret"]
)
def test_a_development_secret_is_refused(env: str, field: str, value: str) -> None:
    given = {**BASE, "secret_key": "s" * 40, field: value}
    with pytest.raises(ValueError, match=f"{field} still has its development value") as refused:
        Settings(env=env, **given)  # type: ignore[arg-type]
    assert value not in str(refused.value)  # the start-up log must not show what it was given
    assert BASE["database_url"] not in str(refused.value)
    assert Settings(env="dev", **given).env == "dev"  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("given", "says"),
    [({}, "platform_client_secret is required"), ({"secret_key": "short"}, "secret_key must be")],
)
def test_a_missing_or_short_secret_is_refused(given: dict[str, str], says: str) -> None:
    secrets = {"secret_key": "s" * 40} if not given else {"platform_client_secret": "x" * 40}
    with pytest.raises(ValueError, match=says):
        Settings(
            env="prod",
            redis_url="redis://cache/0",
            kafka_bootstrap="broker:9092",
            **BASE,
            **secrets,
            **given,
        )  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_the_stand_in_for_core_is_refused_outside_development(env: str) -> None:
    given = {**BASE, "platform_mode": "fake", "secret_key": "s" * 40}
    given["platform_client_secret"] = "x" * 40
    with pytest.raises(ValueError, match="platform_mode must be 'http' outside dev and test"):
        Settings(env=env, **given)  # type: ignore[arg-type]
