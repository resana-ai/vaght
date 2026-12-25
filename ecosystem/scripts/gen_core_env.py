"""Generate compose/env/core.env (the Helm chart builds the same clients from its values).

Run: python3 scripts/gen_core_env.py

The shared Resana Core knows every product's OAuth clients up front: one service client per
product (client credentials, for the Platform API and the product gateway) and one web client per
product web app (authorization code + PKCE). Tier B products keep their own Core edition for
standalone use; in ecosystem mode their API also gets a client here, limited by `allowed_scopes`
to the cross-product calls it is allowed to make (Ahanroba and Niroo hand candidates to Kadr).

Every secret below is a fictional development value; staging and production read them from Vault.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = "http://core.localhost:8080"
SSO = "http://sso.localhost:8180/realms/resana"
AI = "http://ai.localhost:4000/v1"

# product -> (web host port, extra web apps {client id: (port, callback path)})
WEB = {
    "kadr": (3100, {}),
    "pazira": (3200, {"pazira-portal": (3210, "/welcome/api/auth/callback")}),
    "moaref": (3300, {}),
    "fori": (3400, {}),
    "vaght": (3500, {}),
    "shafaf": (3600, {}),
    "tavan": (3700, {"tavan-player": (3710, "/api/auth/callback")}),
    "sohbat": (3800, {"sohbat-room": (3810, "/api/auth/callback")}),
    "tik": (3900, {"tik-portal": (3910, "/api/auth/callback")}),
}
SERVICES = {
    "kadr": ["kadr", "kadr-publisher", "kadr-intake", "kadr-screening"],
    "pazira": ["pazira"],
    "moaref": ["moaref"],
    "fori": ["fori", "fori-bot"],
    "ahanroba": ["ahanroba-api"],
    "niroo": ["niroo-api"],
    "vaght": ["vaght"],
    "shafaf": ["shafaf"],
    "tavan": ["tavan"],
    "sohbat": ["sohbat"],
    "tik": ["tik"],
}
PUBLIC = {"pazira-portal", "tik-portal"}  # phone-first PWAs: PKCE, no client secret
PARTNER_SCOPES = {
    "ahanroba-api": ["kadr.transfers:write"],
    "niroo-api": ["kadr.transfers:write", "pazira.new_hires:write"],
}


def secret(client_id: str) -> str:
    return f"{client_id}-dev-secret"


def clients() -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for product, ids in SERVICES.items():
        for cid in ids:
            entry: dict[str, object] = {
                "id": cid,
                "name": cid.replace("-", " ").title(),
                "kind": "service",
                "secret": secret(cid),
                "product": product,
            }
            if cid in PARTNER_SCOPES:
                entry["allowed_scopes"] = PARTNER_SCOPES[cid]
            out.append(entry)
    for product, (port, extra) in WEB.items():
        apps = {f"{product}-web": (port, "/api/auth/callback"), **extra}
        for cid, (app_port, callback) in apps.items():
            origins = [f"http://{product}.localhost:{app_port}", f"http://localhost:{app_port}"]
            base = callback.removesuffix("/api/auth/callback")
            public = cid in PUBLIC
            out.append(
                {
                    "id": cid,
                    "name": cid.replace("-", " ").title(),
                    "kind": "public" if public else "web",
                    **({} if public else {"secret": secret(cid)}),
                    "product": product,
                    "redirect_uris": [f"{o}{callback}" for o in origins],
                    "post_logout_redirect_uris": [
                        uri
                        for o in origins
                        for uri in (f"{o}{base}/", f"{o}{base}/signin", f"{o}{base}/fa/signin")
                    ],
                }
            )
    return out


LLM = [
    {
        "name": "litellm",
        "kind": "openai",
        "base_url": AI,
        "api_key_env": "LITELLM_CORE_KEY",
        "external": True,
        "data_collection": "deny",
        "max_concurrency": 6,
        "timeout_seconds": 120,
        "tagging": True,
        "models": [
            {"id": "resana-chat", "structured": "json_schema"},
            {"id": "resana-fast", "structured": "json_schema"},
            {"id": "resana-reasoning", "structured": "json_schema"},
            {"id": "resana-chat-free", "structured": "json_object"},
        ],
    }
]
EMBEDDINGS = {
    "name": "litellm",
    "base_url": AI,
    "api_key_env": "LITELLM_CORE_KEY",
    "external": True,
    "models": ["resana-embed"],
}
SSO_PROVIDER = {
    "name": "Resana SSO",
    "issuer": SSO,
    "client_id": "resana-core",
    "client_secret": "resana-core-sso-dev-secret",
    "auto_redirect": False,
    "create_orgs": True,
    "default_role": "recruiter",
}

ENV = {
    "PLATFORM_ENV": "dev",
    "PLATFORM_LOG_JSON": "false",
    "PLATFORM_SECRET_KEY": "dev-only-resana-core-secret-key-0123456789",
    "PLATFORM_DATABASE_URL": "postgresql+asyncpg://platform:platform@postgres:5432/platform",
    "PLATFORM_ISSUER": CORE,
    "PLATFORM_PUBLIC_URL": CORE,
    "PLATFORM_BRAND_NAME_EN": "Resana",
    "PLATFORM_REDIS_URL": "redis://valkey:6379/1",
    "PLATFORM_KAFKA_BOOTSTRAP": "redpanda:9092",
    "PLATFORM_SMTP_HOST": "mailpit",
    "PLATFORM_SMTP_PORT": "1025",
    "PLATFORM_SMTP_STARTTLS": "false",
    "PLATFORM_MAIL_FROM": "Resana <no-reply@resana.localhost>",
    "PLATFORM_INBOUND_DOMAIN": "in.resana.localhost",
    "PLATFORM_STORAGE_BACKEND": "s3",
    "PLATFORM_S3_ENDPOINT": "http://minio:9000",
    "PLATFORM_S3_BUCKET": "resana-files",
    "PLATFORM_S3_REGION": "ir-thr-1",
    "PLATFORM_S3_ACCESS_KEY": "resana",
    "PLATFORM_S3_SECRET_KEY": "dev-only-minio-secret",
    "PLATFORM_QDRANT_URL": "http://qdrant:6333",
    "PLATFORM_WEBHOOK_ALLOW_PRIVATE": "true",
    "PLATFORM_STAFF_EMAILS": json.dumps(["ops@resana.example"]),
    "PLATFORM_LLM_PATIENCE_SECONDS": "60",
    "PLATFORM_LLM_PROVIDERS": json.dumps(LLM),
    "PLATFORM_EMBEDDING_PROVIDER": json.dumps(EMBEDDINGS),
    "PLATFORM_SSO": json.dumps(SSO_PROVIDER),
    "PLATFORM_CLIENTS": json.dumps(clients()),
    "PLATFORM_CORS_ORIGINS": json.dumps(
        [
            f"http://{p}.localhost:{app_port}"
            for p, (port, extra) in WEB.items()
            for app_port in (port, *(v[0] for v in extra.values()))
        ]
    ),
}

HEADER = """\
# Resana Core (shared, ecosystem mode) — generated by scripts/gen_core_env.py; edit the script.
# Fictional development values only. Staging and production read secrets from Vault.
"""

env_file = ROOT / "compose" / "env" / "core.env"
env_file.parent.mkdir(parents=True, exist_ok=True)
env_file.write_text(HEADER + "".join(f"{k}={v}\n" for k, v in ENV.items()), encoding="utf-8")
print(f"wrote {env_file.relative_to(ROOT)}")
