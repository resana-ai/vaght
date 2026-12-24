"""Settings of the AI layer: router, agent runtime, MCP gateway and sandboxes.

Mixed into :class:`resana_core.settings.Settings`, so every field is read from the environment with
the Core prefix (``CORE_AI_FREE_MODELS_ONLY``, ``CORE_SANDBOX_PROVIDER`` …).
"""

import os
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

Route = Literal["fast", "smart", "reasoning", "vision", "long_context", "embed"]
AutonomyMode = Literal["observe", "suggest", "act_with_approval", "autonomous_within_limits"]


class RouteSettings(BaseModel):
    """How a route trades quality for speed. ``quality`` and ``latency`` are exponents on the
    model's prior and on its observed latency relative to ``reference_seconds``."""

    quality: float
    latency: float
    reference_seconds: float
    needs_reasoning: bool = False
    needs_vision: bool = False
    min_context: int = 0
    reasoning_effort: Literal["low", "medium", "high"] | None = None


def default_routes() -> dict[str, RouteSettings]:
    return {
        "fast": RouteSettings(
            quality=0.6, latency=1.6, reference_seconds=2.0, reasoning_effort="low"
        ),
        "smart": RouteSettings(
            quality=1.6, latency=0.5, reference_seconds=10.0, reasoning_effort="medium"
        ),
        "reasoning": RouteSettings(
            quality=1.6,
            latency=0.2,
            reference_seconds=40.0,
            needs_reasoning=True,
            reasoning_effort="high",
        ),
        "vision": RouteSettings(quality=1.0, latency=0.8, reference_seconds=8.0, needs_vision=True),
        "long_context": RouteSettings(
            quality=1.0, latency=0.5, reference_seconds=15.0, min_context=200_000
        ),
    }


class AiLayerSettings(BaseModel):
    # model router
    ai_openrouter_base_url: str = "https://openrouter.ai/api/v1"
    ai_openrouter_api_key: SecretStr = SecretStr("")
    ai_openrouter_api_key_env: str = "OPENROUTER_API_KEY"
    ai_app_url: str = "https://resana.ai"
    ai_app_title: str = "Resana Core"
    ai_free_models_only: bool = True
    ai_model_allow: list[str] = Field(default_factory=list)
    ai_model_deny: list[str] = Field(default_factory=list)
    ai_model_priors: dict[str, float] = Field(default_factory=dict)
    ai_route_models: dict[str, list[str]] = Field(default_factory=dict)
    ai_routes: dict[str, RouteSettings] = Field(default_factory=default_routes)
    ai_prior_size_weight: float = 0.12
    ai_prior_capability_bonus: float = 0.04
    ai_explore_rate: float = 0.05
    ai_prior_success: float = 0.85
    ai_price_reference_per_mtok: float = 5.0
    ai_catalog_seed: str | None = None
    ai_catalog_refresh_hours: float = 6.0
    ai_timeout_seconds: float = 90.0
    ai_connect_timeout_seconds: float = 10.0
    ai_max_candidates: int = 4
    # ``deny`` keeps prompts away from providers that store or train on them; free models served
    # only by such providers then answer 404 and the router parks them (breaker, ``not_found``).
    ai_openrouter_data_collection: Literal["allow", "deny"] = "deny"
    # OpenRouter-side fallbacks (``models``) answer from another model without saying which one
    # failed, so breakers would trip on the wrong model; Core's own loop fails over instead.
    ai_openrouter_fallback_models: bool = False
    ai_json_retries: int = 1
    ai_cache_ttl_seconds: int = 86_400
    ai_breaker_failures: int = 3
    ai_breaker_cooldown_seconds: float = 60.0
    ai_breaker_rate_limit_seconds: float = 60.0
    ai_breaker_provider_reset_seconds: float = 600.0
    ai_breaker_unavailable_seconds: float = 6 * 3600.0
    ai_breaker_auth_seconds: float = 3600.0
    ai_breaker_max_backoff: int = 16
    ai_ewma_alpha: float = 0.2
    ai_default_monthly_tokens: int | None = None
    ai_default_monthly_usd: float | None = None
    ai_trace_content: bool = False
    ai_transcription_url: str | None = None
    ai_transcription_model: str = "whisper-1"
    ai_transcription_api_key: SecretStr = SecretStr("")
    ai_max_audio_bytes: int = 25 * 1024 * 1024
    ai_match_similarity_floor: float = 0.2
    ai_match_similarity_full: float = 0.6

    # agent runtime
    agents_embedded: bool = False  # run the agent worker inside the API process (development)
    agents_definitions_dir: str | None = None  # extra built-in agent YAML files
    agents_lease_seconds: int = 90
    agents_poll_seconds: float = 2.0
    agents_concurrency: int = 4
    agents_default_autonomy: AutonomyMode = "act_with_approval"
    agents_default_max_steps: int = 40
    agents_default_max_tokens: int = 400_000
    agents_default_max_usd: float = 0.0
    agents_default_max_tool_calls: int = 80
    agents_default_outward_per_day: int = 10
    agents_default_write_per_day: int = 200
    agents_approval_ttl_hours: int = 72
    agents_grant_ttl_minutes: int = 1440  # a product's re-check after an approval is allowed once
    agents_step_up_seconds: int = 900
    agents_memory_max_items: int = 200
    agents_tool_result_chars: int = 12_000  # longer tool results are cut before the model sees them
    agents_max_recoveries: int = 3  # a run whose worker died this many times fails
    agents_max_output_tokens: int = 8192  # per model call of a run
    agents_min_output_tokens: int = 512  # a call that could not get this many is not made
    agents_sweep_seconds: float = 30.0  # how often the scheduler expires overdue approvals
    agents_shutdown_seconds: float = 15.0  # on SIGTERM, time for runs to finish their step

    # Copilot: the /copilot page, a first-party public OIDC client of this Core (code + PKCE)
    copilot_enabled: bool = True
    copilot_client_id: str = "resana-copilot"
    copilot_default_agent: str = "resana.hire_copilot"

    # MCP gateway
    mcp_delegated_token_ttl: int = 300
    mcp_tools_cache_seconds: int = 300
    mcp_product_timeout_seconds: float = 30.0
    mcp_product_retry_seconds: float = 30.0  # a product that did not answer is skipped this long
    mcp_allowed_hosts: list[str] = Field(default_factory=list)  # Host headers /mcp accepts
    mcp_instructions: str = (
        "Resana MCP gateway: Core tools (core.*) and the tools of every Resana product active for "
        "your organization, named <product>.<tool>. Outward and critical tools wait for a person's "
        "approval: they return pending_approval with an approval id."
    )

    # sandboxes
    sandbox_provider: Literal["opensandbox", "docker", "disabled"] = "disabled"
    sandbox_domain: str | None = None  # OpenSandbox server, host[:port]
    sandbox_api_key: SecretStr = SecretStr("")
    sandbox_protocol: Literal["http", "https"] = "https"
    sandbox_image: str = "python:3.13-slim"  # the default image
    sandbox_images: list[str] = Field(default_factory=list)  # others callers may ask for
    # Hosts (domains, *.domains, IPs, CIDRs) a sandbox may ask to reach (opensandbox only). A
    # sandbox gets no network unless it asks; an agent's ask (core.run_code with egress) is an
    # outward call that a person approves first.
    sandbox_egress_allow: list[str] = Field(default_factory=list)
    sandbox_docker_host: str = "unix:///var/run/docker.sock"
    sandbox_runtime: str | None = None  # docker: e.g. runsc; gVisor is used when present
    sandbox_cpus: float = 1.0
    sandbox_memory_mb: int = 512
    sandbox_pids: int = 128
    sandbox_tmpfs_mb: int = 64  # size of /workspace and of /tmp
    sandbox_ttl_seconds: int = 600  # the longest (and default) lifetime of a sandbox
    sandbox_ready_seconds: float = 120.0  # time a provider gets to start one
    sandbox_exec_timeout_seconds: int = 60  # the longest a command may run
    sandbox_max_output_bytes: int = 256 * 1024  # per stream; longer output is cut
    sandbox_max_file_bytes: int = 5 * 1024 * 1024
    sandbox_max_per_org: int = 3  # live sandboxes at a time
    sandbox_monthly_seconds: int | None = 36_000  # per org x product unless the plan sets one
    sandbox_reap_seconds: float = 30.0  # how often the scheduler ends expired sandboxes

    def openrouter_key(self) -> str:
        key = self.ai_openrouter_api_key.get_secret_value()
        if key:
            return key
        return (
            os.environ.get(self.ai_openrouter_api_key_env, "")
            if self.ai_openrouter_api_key_env
            else ""
        )
