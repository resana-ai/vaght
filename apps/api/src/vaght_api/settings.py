from functools import lru_cache
from typing import Literal, Self

from pydantic import (
    AnyHttpUrl,
    NonNegativeInt,
    PositiveInt,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every setting is an env var with the ``VAGHT_`` prefix.

    The README "Configuration" table is generated from this class (``scripts/config_table.py``).
    """

    model_config = SettingsConfigDict(
        env_prefix="VAGHT_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    env: Literal["dev", "test", "staging", "prod"] = "dev"  # stricter checks in staging and prod
    root_path: str = "/api"  # HTTPRoute rewrites /api → /
    public_url: AnyHttpUrl = AnyHttpUrl("https://vaght.resana.ai")  # links in messages and events
    # vaght-web: booking pages, /b manage links, /l candidate links, the host dashboard
    web_url: AnyHttpUrl = AnyHttpUrl("https://vaght.resana.ai")
    database_url: PostgresDsn  # postgresql+asyncpg://…
    # connections one web worker may hold: replicas x web_workers x (db_pool_size + db_max_overflow)
    # must stay below the database's max_connections
    db_pool_size: PositiveInt = 10  # connections kept open per web worker
    db_max_overflow: NonNegativeInt = 5  # extra connections in a rush
    web_workers: PositiveInt = 1  # API processes in one container
    redis_url: RedisDsn | None = None  # Valkey; idempotency keys, caches, short-lived state
    kafka_bootstrap: str | None = None  # None disables the outbox relay and consumers (local runs)
    oidc_issuer: AnyHttpUrl  # Resana identity ("Sign in with Resana")
    oidc_jwks_url: AnyHttpUrl  # signing keys of the identity provider
    oidc_audience: str = "vaght"  # `aud` of exchanged (MCP) and service tokens
    # `aud` accepted on a person's token: Core v2 issues those for "resana" (and the client)
    oidc_user_audiences: list[str] = ["resana", "vaght", "vaght-web"]
    # "fake" = in-process stand-in for Resana Core in dev, tests and the compose stack
    platform_mode: Literal["http", "fake"] = "http"
    # Core Platform API
    platform_api_url: AnyHttpUrl = AnyHttpUrl("https://api.resana.ai/platform/v1")
    platform_token_url: AnyHttpUrl | None = None  # client-credentials token endpoint of identity
    platform_client_id: str = "vaght-api"  # the manifest's API client (client_credentials) in Core
    platform_client_secret: SecretStr = SecretStr("")  # from Vault
    core_register: bool = (
        False  # Core v2 loads the manifest itself; true PUTs it at startup instead
    )
    manifest_path: str = "deploy/resana/product.yaml"  # the manifest that `core_register` sends
    gateway_base_url: AnyHttpUrl | None = None  # where Core's product gateway reaches this API
    platform_timeout_seconds: float = 5.0  # per call to Core
    secret_key: SecretStr  # HMAC contact keys and field encryption (Vault in staging/prod)
    otel_endpoint: str | None = None  # OTLP/HTTP, e.g. http://otel-collector:4318
    log_level: str = "INFO"  # DEBUG, INFO, WARNING, ERROR
    cors_origins: list[str] = []  # browsers call the API through the web BFF, so usually empty
    # Host headers the MCP endpoint accepts (DNS-rebinding protection)
    mcp_allowed_hosts: list[str] = [
        "vaght.resana.ai",
        "vaght-api.vaght.svc",
        "vaght-api.vaght.svc:8000",
        "localhost",
        "localhost:8000",
        "vaght-api:8000",
        "localhost:9500",
        "api:8000",
        "test",
    ]
    authz_cache_seconds: int = 60  # cache of Core authorisation answers
    # false: no per-user, token or IP rate limits (CI's contract fuzzing); refused in staging/prod
    rate_limits: bool = True
    # --- calendars (Core's integrations hub; spec §8) -------------------------------------------
    resana_calendar: bool = True  # Core v2's own calendar: other products' events + time off
    zoom_managed_enabled: bool = False  # Allow Core-managed Zoom meetings for enrolled hosts.
    jitsi_base_url: str = ""  # Trusted HTTPS origin, optionally with an installation path.
    google_calendar: bool = False  # Enable after provisioning Google's OAuth client in Core.
    microsoft_calendar: bool = False  # not in Core's hub yet: see docs/integration-requests.md
    caldav_calendar: bool = False  # not in Core's hub yet: see docs/integration-requests.md
    # an in-process CalDAV-like provider ("fake") so sync can be exercised without any account
    test_calendar: bool = False
    busy_horizon_days: int = 60  # how far ahead free/busy is cached
    busy_poll_active_seconds: int = 300  # hosts with a booking page in use
    busy_poll_idle_seconds: int = 1800
    live_busy_timeout_seconds: float = 1.5  # re-check of a calendar right before a booking
    stale_accept_hours: int = 12  # "accept" books on busy data up to this old
    stale_block_hours: int = 2  # "block" (panels) refuses beyond this
    slot_cache_seconds: int = 60
    # --- Sohbat room as a meeting place (spec §9; Sohbat is built in parallel) -------------------
    sohbat_enabled: bool = False
    sohbat_url: AnyHttpUrl | None = None  # e.g. http://sohbat-api.localhost:9300
    sohbat_timeout_seconds: float = 2.0
    # --- reminders and messages (Core comms) -----------------------------------------------------
    send_messages: bool = True  # false: reminders are planned and logged but nothing is sent
    sms_otp_daily_per_host: int = 50
    # proof-of-work "captcha" (no third-party service; reCAPTCHA is unreliable in Iran)
    pow_bits: int = 16
    # a guest's contact data lives this long after the meeting unless the host chooses otherwise
    guest_retention_months: int = 12

    @field_validator("jitsi_base_url")
    @classmethod
    def _jitsi_base(cls, value: str) -> str:
        from vaght_api.domain.meetings import trusted_jitsi_base

        return trusted_jitsi_base(value)

    @property
    def sohbat_available(self) -> bool:
        return self.sohbat_enabled and self.sohbat_url is not None

    @model_validator(mode="after")
    def _production_guards(self) -> Self:
        if self.env in {"staging", "prod"}:
            for name, value in self:
                secret = value.get_secret_value() if isinstance(value, SecretStr) else ""
                if secret.startswith(("dev-only", "change-me")) or secret.endswith("-dev-secret"):
                    raise ValueError(f"{name} still has its development value")
            if not self.platform_client_secret.get_secret_value():
                raise ValueError("platform_client_secret is required in staging and prod")
            if self.platform_mode != "http":
                raise ValueError("platform_mode must be 'http' outside dev and test")
            if self.redis_url is None or self.kafka_bootstrap is None:
                raise ValueError("redis_url and kafka_bootstrap are required in staging and prod")
            if len(self.secret_key.get_secret_value()) < 32:
                raise ValueError("secret_key must be at least 32 characters")
            if not self.rate_limits:
                raise ValueError("rate_limits cannot be switched off in staging and prod")
        return self

    @property
    def secret_bytes(self) -> bytes:
        return self.secret_key.get_secret_value().encode()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
