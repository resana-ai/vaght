import uvicorn

from vaght_api.settings import get_settings


def main() -> None:
    uvicorn.run(
        "vaght_api.main:create_app",
        factory=True,
        host="0.0.0.0",  # noqa: S104 — container port
        port=8000,
        root_path=get_settings().root_path,  # HTTPRoute rewrites /api → /; docs and links keep /api
        workers=get_settings().web_workers,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_config=None,  # structlog owns logging (JSON lines)
        access_log=False,  # requests are logged by MetricsMiddleware, without health probes
        timeout_graceful_shutdown=20,
    )


if __name__ == "__main__":
    main()
