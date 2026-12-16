"""``python -m vaght_sync``: run the loops until SIGTERM; health and metrics on the worker port."""

import os
import signal
import time

import anyio
import structlog
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from vaght_api.db import create_sessionmaker
from vaght_api.main import build_platform
from vaght_api.services.calendars import CalendarGateway
from vaght_api.settings import get_settings
from vaght_common.logs import configure_logging
from vaght_sync.loops import LOOPS, Context

log = structlog.get_logger()


async def serve_health(port: int) -> None:
    """A minimal HTTP endpoint for probes and Prometheus (no web framework needed here)."""

    async def handle(stream: anyio.abc.SocketStream) -> None:
        async with stream:
            request = (await stream.receive(4096)).decode(errors="replace")
            path = request.split(" ")[1] if request.count(" ") >= 2 else "/"
            body, kind = (
                (generate_latest(), CONTENT_TYPE_LATEST)
                if path.startswith("/metrics")
                else (b'{"status":"ok"}', "application/json")
            )
            head = f"HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
            await stream.send(head.encode() + body)

    listener = await anyio.create_tcp_listener(local_port=port)
    async with listener:
        await listener.serve(handle)


async def main() -> None:  # pragma: no cover - exercised in the local stack
    settings = get_settings()
    configure_logging(settings.log_level)
    engine, sessionmaker = create_sessionmaker(str(settings.database_url))
    platform = build_platform(settings)
    ctx = Context(
        settings, sessionmaker, platform, CalendarGateway(platform, settings, sessionmaker)
    )
    stop = anyio.Event()
    last = {name: 0.0 for name, _, _ in LOOPS}
    log.info("sync_started", loops=[name for name, _, _ in LOOPS])
    try:
        async with anyio.create_task_group() as tg:

            async def watch_signals() -> None:
                with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                    async for _ in signals:
                        stop.set()
                        return

            tg.start_soon(watch_signals)
            tg.start_soon(serve_health, int(os.environ.get("VAGHT_SYNC_PORT", "8000")))
            while not stop.is_set():
                mono = time.monotonic()
                for name, every, loop in LOOPS:
                    if mono - last[name] >= every:
                        last[name] = mono
                        try:
                            await loop(ctx)
                        except Exception:  # a failing loop is logged and retried at its next turn
                            log.exception("loop_failed", loop=name)
                with anyio.move_on_after(1):
                    await stop.wait()
            tg.cancel_scope.cancel()
    finally:
        await platform.aclose()
        await engine.dispose()


def run() -> None:  # pragma: no cover
    anyio.run(main)


if __name__ == "__main__":  # pragma: no cover
    run()
