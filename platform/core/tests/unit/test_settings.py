import pytest
from pydantic import SecretStr, ValidationError

from resana_core.settings import Settings


def test_production_settings_refuse_unsafe_values() -> None:
    strong = "s" * 40
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(env="production", secret_key=SecretStr("short"), _env_file=None)
    with pytest.raises(ValidationError, match="SECURE_COOKIES"):
        Settings(env="production", secret_key=SecretStr(strong), _env_file=None)
    with pytest.raises(ValidationError, match="SMTP_HOST"):
        Settings(
            env="production", secret_key=SecretStr(strong), secure_cookies=True, _env_file=None
        )
    with pytest.raises(ValidationError, match="CLAMD_HOST"):
        Settings(
            env="production",
            secret_key=SecretStr(strong),
            secure_cookies=True,
            smtp_host="smtp.example.com",
            require_malware_scan=True,
            _env_file=None,
        )
    with pytest.raises(ValidationError, match="must be set"):
        Settings(env="dev", secret_key=SecretStr(""), _env_file=None)
    ok = Settings(
        env="production",
        secret_key=SecretStr(strong),
        secure_cookies=True,
        smtp_host="smtp.example.com",
        _env_file=None,
    )
    assert ok.is_dev is False
    assert Settings(env="test", secret_key=SecretStr(strong), _env_file=None).is_dev is True


def test_plain_postgres_uris_are_used_with_asyncpg_and_sessions_go_direct() -> None:
    settings = Settings(
        env="test",
        secret_key=SecretStr("s" * 40),
        database_url="postgresql://core:pw@core-pooler-rw:5432/core",
        database_direct_url="postgres://core:pw@core-pg-rw.prod:5432/core",
        _env_file=None,
    )
    assert settings.database_url == "postgresql+asyncpg://core:pw@core-pooler-rw:5432/core"
    assert settings.database_direct_url == "postgresql+asyncpg://core:pw@core-pg-rw.prod:5432/core"
    assert settings.session_dsn == "postgresql://core:pw@core-pg-rw.prod:5432/core"
    pooled_only = Settings(
        env="test",
        secret_key=SecretStr("s" * 40),
        database_url="postgresql+asyncpg://core:pw@db:5432/core",
        _env_file=None,
    )
    assert pooled_only.session_dsn == "postgresql://core:pw@db:5432/core"


def test_bot_api_urls_take_a_relay_under_the_new_and_the_old_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default = Settings(_env_file=None)
    assert default.telegram_api_url == "https://api.telegram.org"
    assert default.bale_api_url == "https://tapi.bale.ai"
    monkeypatch.setenv("CORE_TELEGRAM_API_URL", "https://relay.example.ir/telegram")
    monkeypatch.setenv("CORE_BALE_API_BASE", "http://bale-bot-api:8081")
    named = Settings(_env_file=None)
    assert named.telegram_api_url == "https://relay.example.ir/telegram"
    assert named.bale_api_url == "http://bale-bot-api:8081"
    monkeypatch.delenv("CORE_TELEGRAM_API_URL")
    monkeypatch.setenv("CORE_TELEGRAM_API_BASE", "http://telegram-bot-api:8081")
    assert Settings(_env_file=None).telegram_api_url == "http://telegram-bot-api:8081"
    given = Settings(telegram_api_url="http://127.0.0.1:8081", _env_file=None)
    assert given.telegram_api_url == "http://127.0.0.1:8081"
