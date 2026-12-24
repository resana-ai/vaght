import asyncio
import struct
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ScanResult:
    status: str
    engine: str
    detail: str | None = None


class ScannerUnavailableError(Exception):
    pass


class ClamdScanner:
    def __init__(self, host: str, port: int = 3310, *, timeout: float = 60.0) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._version: str | None = None

    async def _exchange(self, payload: list[bytes]) -> bytes:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), timeout=5
            )
        except (OSError, TimeoutError) as exc:
            raise ScannerUnavailableError(f"clamd unreachable: {exc}") from exc
        try:
            for part in payload:
                writer.write(part)
            await writer.drain()
            return await asyncio.wait_for(reader.read(), timeout=self._timeout)
        finally:
            writer.close()
            await writer.wait_closed()

    async def version(self) -> str:
        if self._version is None:
            self._version = (await self._exchange([b"zVERSION\0"])).rstrip(b"\0").decode().strip()
        return self._version

    async def scan(self, data: bytes) -> ScanResult:
        chunks = [b"zINSTREAM\0"]
        for start in range(0, len(data), 1 << 16):
            piece = data[start : start + (1 << 16)]
            chunks.append(struct.pack("!L", len(piece)) + piece)
        chunks.append(struct.pack("!L", 0))
        reply = (await self._exchange(chunks)).rstrip(b"\0").decode(errors="replace").strip()
        engine = await self.version()
        if reply.endswith("OK"):
            return ScanResult("clean", engine)
        if reply.endswith("FOUND"):
            signature = reply.removeprefix("stream:").removesuffix("FOUND").strip()
            return ScanResult("infected", engine, signature)
        return ScanResult("error", engine, reply[:200])

    async def ping(self) -> bool:
        try:
            return (await self._exchange([b"zPING\0"])).startswith(b"PONG")
        except ScannerUnavailableError:
            return False
