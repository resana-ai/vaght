import os
import re
from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from resana_core.ai.config import AiLayerSettings


class LlmModel(BaseModel):
    id: str
    structured: Literal["json_schema", "json_object", "tools"] = "json_schema"
    input_cost_per_mtok: float = 0.0
    output_cost_per_mtok: float = 0.0


class LlmProvider(BaseModel):
    name: str
    kind: Literal["openai", "anthropic"] = "openai"
    base_url: str
    models: list[LlmModel]
    api_key: SecretStr = SecretStr("")
    api_key_env: str | None = None
    external: bool = True
    require_free: bool = False
    timeout_seconds: float = 120.0
    max_concurrency: int = 4
    headers: dict[str, str] = Field(default_factory=dict)
    data_collection: Literal["allow", "deny"] = "deny"

    @model_validator(mode="after")
    def _free_only(self) -> LlmProvider:
        if self.require_free:
            paid = [m.id for m in self.models if not m.id.endswith(":free")]
            if paid:
                raise ValueError(f"provider {self.name} only allows free models, got {paid}")
        return self

    def key(self) -> str:
        if self.api_key_env:
            return os.environ.get(self.api_key_env, "")
        return self.api_key.get_secret_value()

    def ready(self) -> bool:
        return not self.api_key_env or bool(self.key())


class EmbeddingProvider(BaseModel):
    name: str
    base_url: str
    models: list[str]
    api_key: SecretStr = SecretStr("")
    api_key_env: str | None = None
    external: bool = True
    require_free: bool = False
    timeout_seconds: float = 30.0

    @model_validator(mode="after")
    def _free_only(self) -> EmbeddingProvider:
        if self.require_free:
            paid = [m for m in self.models if not m.endswith(":free")]
            if paid:
                raise ValueError(
                    f"embedding provider {self.name} only allows free models, got {paid}"
                )
        return self

    def key(self) -> str:
        if self.api_key_env:
            return os.environ.get(self.api_key_env, "")
        return self.api_key.get_secret_value()

    def ready(self) -> bool:
        return not self.api_key_env or bool(self.key())


class LoginProvider(BaseModel):
    """An identity provider people may sign in with (``CORE_LOGIN_PROVIDERS``, JSON keyed by id).

    ``oidc`` providers are driven by their discovery document at ``issuer``; ``github`` uses
    GitHub's OAuth app endpoints and its API for the verified e-mail.
    """

    kind: Literal["oidc", "github"] = "oidc"
    label: str
    client_id: str
    client_secret: SecretStr | None = None
    issuer: str | None = None
    issuer_aliases: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=lambda: ["openid", "email", "profile"])
    token_auth: Literal["client_secret_basic", "client_secret_post"] = "client_secret_basic"
    pkce: bool = True
    authorize_url: str | None = None
    token_url: str | None = None
    api_url: str | None = None
    link_by_email: bool = True


class ClientConfig(BaseModel):
    id: str
    name: str
    kind: Literal["service", "web", "agent", "public"]
    secret: SecretStr | None = None
    redirect_uris: list[str] = Field(default_factory=list)
    post_logout_redirect_uris: list[str] = Field(default_factory=list)
    product: str | None = None
    first_party: bool = True
    # what the client may be granted, as a manifest client's `scopes`; the core.* names listed
    # are its default scopes
    scopes: list[str] = Field(default_factory=list)


MESSENGER_UPDATES: dict[str, Literal["webhook", "poll"]] = {"telegram": "webhook", "bale": "poll"}


class Settings(AiLayerSettings, BaseSettings):  # AI layer fields: resana_core/ai/config.py
    model_config = SettingsConfigDict(
        env_prefix="CORE_",
        env_file=".env",
        extra="ignore",
        env_nested_delimiter="__",
        hide_input_in_errors=True,
        validate_by_name=True,  # fields with a second env name (below) still take their own name
    )

    env: Literal["dev", "test", "e2e", "staging", "production"] = "dev"
    issuer: str = "http://localhost:8080"
    public_url: str = "http://localhost:8080"
    # The origin product servers reach Core at inside the cluster or compose network
    # (http://core:8080), for file links a service asks for with ``for=service``. Browser-facing
    # links stay on public_url. Defaults to public_url.
    internal_url: str | None = None
    brand_name_fa: str = "رسانا"
    brand_name_en: str = "Resana"
    support_email: str = "support@localhost"

    database_url: str = "postgresql+asyncpg://core:core@localhost:5432/core"
    # Postgres itself, not a transaction-mode pooler (PgBouncer): migrations, LISTEN/NOTIFY and
    # the scheduler's leader lock need a session of their own. Defaults to database_url.
    database_direct_url: str | None = None
    db_pool_size: int = 10
    db_max_overflow: int = 10
    redis_url: str | None = None
    kafka_bootstrap: str | None = None
    # Topics Core creates for the product events it consumes (core.* topics are created by the
    # broker or its operator).
    kafka_topic_partitions: int = 3
    kafka_replication_factor: int = 1

    secret_key: SecretStr = SecretStr("")
    session_cookie: str = "resana_session"
    session_days: int = 30
    access_token_ttl: int = 900
    refresh_token_days: int = 30
    service_token_ttl: int = 3600
    # a service token for another product's API (cross-product scopes, ScopeSpec.accepts_from)
    cross_product_token_ttl: int = 300
    login_code_ttl_minutes: int = 10
    otp_ttl_minutes: int = 5
    # Codes (sign-in, verification, OTP) one destination may be sent per window, per purpose.
    otp_per_destination: int = 5
    otp_window_seconds: int = 900
    # An account deletion waits this long, cancellable from the account page, before the
    # scheduler erases the account (and tells products with core.user.deleted).
    dsr_erase_after_hours: int = 72
    # Published outbox rows are kept this long (the event bus keeps its own copy), then deleted.
    outbox_retention_days: int = 7
    secure_cookies: bool = False
    clients: list[ClientConfig] = Field(default_factory=list)
    product_manifests: str | None = None
    allow_dynamic_registration: bool = True
    staff_emails: list[str] = Field(default_factory=list)

    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_tls: bool = False
    mail_from: str = "Resana <no-reply@localhost>"
    inbound_domain: str = "in.localhost"
    inbound_smtp_host: str = "0.0.0.0"
    inbound_smtp_port: int = 2525
    inbound_max_bytes: int = 15 * 1024 * 1024

    sms_provider: Literal["kavenegar", "smsir", "smtp"] | None = None
    sms_api_key: SecretStr | None = None
    sms_sender: str | None = None
    sms_template: str | None = None
    sms_smtp_domain: str | None = "sms.localhost"
    sms_smtp_subject: str = "SMS"

    # The Bot API origins. A Core hosted in Iran reaches Telegram through a relay, and Telegram's
    # self-hosted Bot API server has its own URL; methods go to {url}/bot{token}/{method}. The
    # older CORE_TELEGRAM_API_BASE and CORE_BALE_API_BASE are still read.
    telegram_api_url: str = Field(
        "https://api.telegram.org",
        validation_alias=AliasChoices("CORE_TELEGRAM_API_URL", "CORE_TELEGRAM_API_BASE"),
    )
    bale_api_url: str = Field(
        "https://tapi.bale.ai",
        validation_alias=AliasChoices("CORE_BALE_API_URL", "CORE_BALE_API_BASE"),
    )
    eitaa_api_base: str = "https://eitaayar.ir/api"
    bot_tokens: dict[str, SecretStr] = Field(default_factory=dict)
    # How Core takes the updates of a bot a product connected, per provider: "webhook" (setWebhook
    # to {public_url}/webhooks/messengers/{id} with a secret_token; needs an https public URL, else
    # Core polls) or "poll" (the scheduler's messenger_poll job calls getUpdates). Bale polls by
    # default: whether it sends the secret_token header back is not verified.
    messenger_updates: dict[str, Literal["webhook", "poll"]] = Field(
        default_factory=lambda: dict(MESSENGER_UPDATES)
    )
    messenger_poll_seconds: float = 1.0
    messenger_poll_timeout_seconds: int = 25  # getUpdates long-poll per pass
    messenger_poll_concurrency: int = 20
    messenger_hook_token_ttl: int = 300
    messenger_update_retention_days: int = 7  # delivered and dead-lettered rows, then deleted
    messenger_ping_per_minute: int = 5  # test deliveries to a product's bot hook, per org
    sms_webhook_secret: SecretStr | None = None
    # Replies that opt a number out of an org's SMS outreach (compared after folding digits and
    # Persian letters, spaces removed).
    sms_stop_words: list[str] = Field(
        default_factory=lambda: [
            "لغو",
            "لغو11",
            "stop",
            "11",
            "unsubscribe",
            "انصراف",
        ]
    )
    # Kavenegar delivery-report status codes: failed (hard ones stop the enrollment) and delivered.
    sms_failed_statuses: list[int] = Field(default_factory=lambda: [6, 11, 14, 16])
    sms_hard_fail_statuses: list[int] = Field(default_factory=lambda: [11, 14])
    sms_delivered_statuses: list[int] = Field(default_factory=lambda: [10])
    # Requirement matching (POST /match/score with requirements and a candidate).
    match_requirement_floor: float = 0.62
    match_must_weight: float = 0.7
    match_nice_default: float = 0.5
    audit_batch_max: int = 500
    time_zone: str = "Asia/Tehran"
    default_locale: Literal["fa", "en"] = "fa"
    quiet_hours: str | None = "22:00-08:00"
    sequence_daily_cap: int = 200
    sequence_step_delay_days: int = 3
    sequence_batch_size: int = 50
    sequence_retry_hours: int = 12
    contact_request_days: int = 14
    contact_request_max_chars: int = 2000
    network_search_pool: int = 5000
    network_semantic_weight: float = 0.6
    network_semantic_floor: float = 0.45
    hire_record_days: int = 90
    handoff_hours: int = 72
    handoff_file_url_seconds: int = 600
    handoff_url_template: str = "{public_url}/import/{id}"
    reference_region: str = "IR"

    storage_backend: Literal["filesystem", "s3"] = "filesystem"
    storage_path: str = "./var/files"
    s3_endpoint: str | None = None
    s3_bucket: str = "resana-files"
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_server_side_encryption: str | None = "AES256"
    max_upload_bytes: int = 15 * 1024 * 1024
    # Accepted upload types; content is sniffed and must agree with the declared type.
    upload_types: list[str] = Field(
        default_factory=lambda: [
            "application/pdf",
            "application/zip",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/msword",
            "application/rtf",
            "application/json",
            "text/plain",
            "text/csv",
            "text/calendar",
            "image/png",
            "image/jpeg",
            "image/webp",
            "image/heic",
            "audio/ogg",
            "audio/mpeg",
            "audio/mp4",
            "audio/wav",
            "audio/webm",
        ]
    )
    clamd_host: str | None = None
    clamd_port: int = 3310
    require_malware_scan: bool = False

    llm_providers: list[LlmProvider] = Field(default_factory=list)
    embedding_provider: EmbeddingProvider | None = None
    ai_pii_masking: bool = True
    prompts_dir: str | None = None
    migrations_root: str | None = None
    ocr_command: str | None = "tesseract"
    ocr_languages: str = "fas+eng"

    zarinpal_merchant_id: SecretStr | None = None
    zarinpal_sandbox: bool = True
    # Sign-in with other identity providers. Each preset is on only when its client id and
    # secret are set; CORE_LOGIN_PROVIDERS adds any other OpenID Connect provider.
    login_providers: dict[str, LoginProvider] = Field(default_factory=dict)
    login_state_minutes: int = 10
    login_discovery_seconds: int = 3600
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_issuer: str = "https://accounts.google.com"
    microsoft_client_id: str | None = None
    microsoft_client_secret: SecretStr | None = None
    microsoft_tenant: str = "common"
    microsoft_issuer: str = "https://login.microsoftonline.com/{tenant}/v2.0"
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_authorize_url: str = "https://github.com/login/oauth/authorize"
    github_token_url: str = "https://github.com/login/oauth/access_token"
    github_api_url: str = "https://api.github.com"
    linkedin_client_id: str | None = None
    linkedin_client_secret: SecretStr | None = None
    linkedin_issuer: str = "https://www.linkedin.com/oauth"

    @field_validator("login_providers")
    @classmethod
    def _provider_ids(cls, value: dict[str, LoginProvider]) -> dict[str, LoginProvider]:
        for key, provider in value.items():
            if not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", key) or key == "code":
                raise ValueError(f"login provider id {key!r} must be 2-32 of a-z, 0-9 and '-'")
            if provider.kind == "oidc" and not provider.issuer:
                raise ValueError(f"login provider {key!r} needs an issuer")
            if provider.kind == "github" and not (
                provider.authorize_url and provider.token_url and provider.api_url
            ):
                raise ValueError(f"login provider {key!r} needs authorize, token and API URLs")
        return value

    def identity_providers(self) -> dict[str, LoginProvider]:
        """The providers people can use now: configured presets, then CORE_LOGIN_PROVIDERS."""
        out: dict[str, LoginProvider] = {}
        if self.google_client_id and self.google_client_secret:
            out["google"] = LoginProvider(
                label="Google",
                client_id=self.google_client_id,
                client_secret=self.google_client_secret,
                issuer=self.google_issuer,
                issuer_aliases=["accounts.google.com"],
            )
        if self.microsoft_client_id and self.microsoft_client_secret:
            out["microsoft"] = LoginProvider(
                label="Microsoft",
                client_id=self.microsoft_client_id,
                client_secret=self.microsoft_client_secret,
                issuer=self.microsoft_issuer.format(tenant=self.microsoft_tenant),
            )
        if self.github_client_id and self.github_client_secret:
            out["github"] = LoginProvider(
                kind="github",
                label="GitHub",
                client_id=self.github_client_id,
                client_secret=self.github_client_secret,
                scopes=["read:user", "user:email"],
                token_auth="client_secret_post",  # noqa: S106 - an auth method name, not a secret
                authorize_url=self.github_authorize_url,
                token_url=self.github_token_url,
                api_url=self.github_api_url,
            )
        if self.linkedin_client_id and self.linkedin_client_secret:
            out["linkedin"] = LoginProvider(
                label="LinkedIn",
                client_id=self.linkedin_client_id,
                client_secret=self.linkedin_client_secret,
                issuer=self.linkedin_issuer,
                token_auth="client_secret_post",  # noqa: S106 - an auth method name, not a secret
                pkce=False,
            )
        out.update(self.login_providers)
        return out

    webhook_allow_private: bool = False
    webhook_timeout_seconds: float = 10.0
    webhook_max_age_hours: int = 24
    cors_origins: list[str] = Field(default_factory=list)
    ratelimit_login_per_minute: int = 10
    log_level: str = "INFO"
    log_json: bool = True
    otel_endpoint: str | None = None
    # Bearer token Prometheus sends for the API's /metrics; unset leaves /metrics open (dev).
    metrics_token: SecretStr | None = None
    workers_embedded: bool = False
    # The scheduler role (resana-core scheduler): a standby retries the leader lock, and the
    # leader checks its lock connection, every scheduler_standby_seconds.
    scheduler_standby_seconds: float = 10.0
    scheduler_outreach_seconds: float = 30.0
    scheduler_contact_requests_seconds: float = 900.0
    scheduler_cleanup_seconds: float = 3600.0
    scheduler_backlog_seconds: float = 30.0
    scheduler_erasure_seconds: float = 300.0
    scheduler_retention_seconds: float = 3600.0

    @field_validator("database_url", "database_direct_url")
    @classmethod
    def _asyncpg_scheme(cls, url: str | None) -> str | None:
        """Accept the plain ``postgresql://`` URIs operators publish (CloudNativePG's app
        secret, managed databases) and use them with asyncpg."""
        if url is None:
            return None
        for plain in ("postgresql://", "postgres://"):
            if url.startswith(plain):
                return "postgresql+asyncpg://" + url.removeprefix(plain)
        return url

    @property
    def session_dsn(self) -> str:
        """asyncpg DSN for work that needs a whole Postgres session (see database_direct_url)."""
        url = self.database_direct_url or self.database_url
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)

    @model_validator(mode="after")
    def _guard_production(self) -> Settings:
        key = self.secret_key.get_secret_value()
        if self.env in ("staging", "production"):
            if len(key) < 32:
                raise ValueError("CORE_SECRET_KEY must be at least 32 characters")
            if not self.secure_cookies:
                raise ValueError("CORE_SECURE_COOKIES must be true outside dev")
            if not self.smtp_host:
                raise ValueError("CORE_SMTP_HOST is required outside dev")
            if self.require_malware_scan and not self.clamd_host:
                raise ValueError("CORE_CLAMD_HOST is required when scanning is mandatory")
        elif len(key) < 32:
            raise ValueError("CORE_SECRET_KEY must be set to at least 32 characters")
        return self

    @property
    def is_dev(self) -> bool:
        return self.env in ("dev", "test", "e2e")


@lru_cache
def get_settings() -> Settings:
    return Settings()
