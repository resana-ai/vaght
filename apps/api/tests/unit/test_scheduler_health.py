"""A connect-only health probe must leave the scheduler serving the next check."""

import anyio
import pytest

from vaght_api.jobs.scheduler import serve_health


@pytest.mark.anyio
async def test_tcp_health_probe_and_metrics_share_a_listener(
    monkeypatch: pytest.MonkeyPatch, free_tcp_port: int
) -> None:
    port = free_tcp_port
    listener = await anyio.create_tcp_listener(local_host="127.0.0.1", local_port=port)

    async def local(*, local_port: int) -> anyio.abc.Listener[anyio.abc.SocketStream]:
        assert local_port == port
        return listener

    monkeypatch.setattr(anyio, "create_tcp_listener", local)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(serve_health, port)
        with anyio.fail_after(4):
            # Some service monitors close immediately after checking the TCP connection.
            async with await anyio.connect_tcp("127.0.0.1", port):
                pass
            for path, expected in (("/healthz", b'"status":"ok"'), ("/metrics", b"vaght_job_runs")):
                async with await anyio.connect_tcp("127.0.0.1", port) as stream:
                    await stream.send(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
                    response = bytearray()
                    async for data in stream:
                        response.extend(data)
                    assert response.startswith(b"HTTP/1.1 200")
                    assert expected in response
        tasks.cancel_scope.cancel()
