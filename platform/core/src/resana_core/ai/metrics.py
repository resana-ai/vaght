"""Prometheus metrics of the AI layer (scraped from ``/metrics`` of every role)."""

from prometheus_client import Counter, Gauge, Histogram

AI_REQUESTS = Counter(
    "core_ai_requests_total",
    "Model calls by route, model, product and outcome",
    ["route", "model", "product", "outcome"],
)
AI_TOKENS = Counter(
    "core_ai_tokens_total",
    "Tokens by route, model, product and direction",
    ["route", "model", "product", "direction"],
)
AI_COST = Counter("core_ai_cost_usd_total", "Model spend in USD", ["route", "model", "product"])
AI_LATENCY = Histogram(
    "core_ai_latency_seconds",
    "Model call latency",
    ["route", "model"],
    buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120),
)
AI_TTFT = Histogram(
    "core_ai_time_to_first_token_seconds",
    "Time to the first streamed token",
    ["route", "model"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 15),
)
AI_FALLBACKS = Counter(
    "core_ai_fallbacks_total", "Candidates skipped after a failure", ["route", "reason"]
)
AI_BREAKER_OPEN = Counter(
    "core_ai_breaker_open_total", "Circuit breakers opened", ["model", "reason"]
)
AI_CACHE = Counter("core_ai_cache_total", "Temperature-0 cache lookups", ["result"])
AI_BUDGET_REJECTED = Counter(
    "core_ai_budget_rejected_total", "Calls refused by an org × product budget", ["product"]
)
AI_PII_MASKED = Counter(
    "core_ai_pii_masked_total", "Personal values masked before a model", ["kind"]
)
AI_CATALOG_MODELS = Gauge(
    "core_ai_catalog_models", "Models in the routing catalog", ["kind", "free"]
)

AGENT_RUNS = Counter("core_agent_runs_total", "Agent runs finished by state", ["agent", "status"])
AGENT_STEPS = Counter("core_agent_steps_total", "Agent loop steps", ["agent", "kind"])
AGENT_TOOL_CALLS = Counter(
    "core_agent_tool_calls_total",
    "Agent tool calls by class and decision",
    ["tool_class", "decision"],
)
AGENT_RUNNABLE = Gauge("core_agent_runs_runnable", "Runs waiting for an agents worker")
APPROVALS = Counter(
    "core_approvals_total", "Approvals by action class and decision", ["action_class", "decision"]
)

MCP_CALLS = Counter("core_mcp_tool_calls_total", "MCP gateway tool calls", ["product", "outcome"])
MCP_PRODUCT_UP = Gauge(
    "core_mcp_product_up", "Whether a product's MCP server answered", ["product"]
)

SANDBOX_EXECS = Counter("core_sandbox_execs_total", "Sandbox executions", ["provider", "outcome"])
SANDBOX_SECONDS = Counter("core_sandbox_seconds_total", "Sandbox wall-clock seconds", ["provider"])
SANDBOX_LIVE = Gauge("core_sandboxes_live", "Live sandboxes", ["provider"])
