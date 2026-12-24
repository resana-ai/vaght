"""What every sandbox provider offers: an isolated machine that runs commands and holds files
under ``/workspace`` for a limited time, with no network unless a sandbox is created with an
egress allowlist (only providers that can enforce one take it)."""

import ipaddress
import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Protocol

WORKSPACE = "/workspace"
LABEL = "resana.core.sandbox"  # provider-side marker: the Core sandbox id
LABEL_ORG = "resana.core.org"


class SandboxError(Exception):
    """The provider could not do what was asked."""


class SandboxGoneError(SandboxError):
    """The sandbox no longer exists at the provider (expired, killed or reaped)."""


class SandboxFileError(SandboxError):
    """A file is missing, too large or not a regular file."""


@dataclass(frozen=True, slots=True)
class Limits:
    cpus: float
    memory_mb: int
    pids: int
    disk_mb: int  # size of the writable /workspace and /tmp

    def public(self) -> dict[str, float | int]:
        return {
            "cpus": self.cpus,
            "memory_mb": self.memory_mb,
            "pids": self.pids,
            "disk_mb": self.disk_mb,
        }


@dataclass(frozen=True, slots=True)
class Spec:
    sandbox_id: str
    org_id: str
    image: str
    ttl_seconds: int
    limits: Limits
    env: dict[str, str] = field(default_factory=dict)
    egress: tuple[str, ...] = ()  # hosts the sandbox may connect to; empty: no network


@dataclass(slots=True)
class ExecResult:
    exit_code: int | None
    stdout: str
    stderr: str
    duration: float
    timed_out: bool = False
    truncated: bool = False
    sandbox_killed: bool = False  # the command outlived its kill and the sandbox went with it

    def public(self) -> dict[str, object]:
        return {
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": round(self.duration * 1000),
            "timed_out": self.timed_out,
            "truncated": self.truncated,
        }


class Provider(Protocol):
    name: str
    egress: bool  # whether it can let a sandbox out to the hosts in Spec.egress, and only those

    async def create(self, spec: Spec) -> str:
        """Start a sandbox and return the provider's reference to it."""
        ...

    async def exec(
        self,
        ref: str,
        argv: list[str],
        *,
        seconds: int,
        max_output: int,
        cwd: str = WORKSPACE,
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        """Run a command; it is killed once ``seconds`` pass."""
        ...

    async def write_file(self, ref: str, path: str, data: bytes) -> None: ...

    async def read_file(self, ref: str, path: str, max_bytes: int) -> bytes: ...

    async def destroy(self, ref: str) -> None:
        """Remove the sandbox; removing one that is already gone is not an error."""
        ...

    async def close(self) -> None: ...


def workspace_path(path: str) -> str:
    """An absolute, normalized path inside ``/workspace`` (relative paths are taken from it)."""
    raw = str(path or "").strip()
    if not raw or "\x00" in raw:
        raise SandboxFileError("a file path is required")
    full = posixpath.normpath(posixpath.join(WORKSPACE, raw))
    if full != WORKSPACE and not full.startswith(f"{WORKSPACE}/"):
        raise SandboxFileError(f"files live under {WORKSPACE}")
    if full == WORKSPACE:
        raise SandboxFileError("name a file, not the workspace itself")
    return full


def clip(data: bytes, limit: int) -> tuple[str, bool]:
    """Decode output, cutting it at ``limit`` bytes."""
    if len(data) <= limit:
        return data.decode("utf-8", "replace"), False
    return data[:limit].decode("utf-8", "ignore"), True


_DOMAIN = re.compile(
    r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
)


def egress_host(raw: str) -> str:
    """A host a sandbox may be let out to: a domain, ``*.domain``, an IP address or a CIDR."""
    host = str(raw or "").strip().lower().rstrip(".")
    try:
        return str(ipaddress.ip_network(host, strict=False))
    except ValueError:
        pass
    if len(host) > 253 or not _DOMAIN.match(host):
        raise ValueError(f"{raw!r} is not a domain, IP address or CIDR")
    return host


def egress_allowed(host: str, patterns: Iterable[str]) -> bool:
    """Whether ``host`` (as :func:`egress_host` gives it) falls within one of ``patterns``: the
    same name, a name under a ``*.domain`` pattern, or an address inside a pattern's network."""
    try:
        asked: ipaddress.IPv4Network | ipaddress.IPv6Network | None = ipaddress.ip_network(host)
    except ValueError:
        asked = None
    for raw in patterns:
        pattern = str(raw).strip().lower().rstrip(".")
        if asked is not None:
            try:
                network = ipaddress.ip_network(pattern, strict=False)
            except ValueError:
                continue
            if asked.version == network.version and asked.subnet_of(network):  # type: ignore[arg-type]
                return True
        elif host == pattern or (pattern.startswith("*.") and fnmatchcase(host, pattern)):
            return True
    return False
