# 0005. Two sandbox providers: hardened Docker without a network, OpenSandbox with an egress policy

Status: accepted

## Context

Agents need to run code: pipeline analytics, spreadsheet transformations, grading take-home
assignments. The code is written by a model or by a candidate and must be treated as hostile. Core
runs self-hosted on servers that may only have a Docker engine, and in production next to an
OpenSandbox server.

## Decision

- `CORE_SANDBOX_PROVIDER` is `disabled` by default, `docker` or `opensandbox`.
- **docker**: every container has no network (`NetworkMode: none`), a read-only root with size-capped
  tmpfs `/workspace` and `/tmp`, user `nobody`, no capabilities, `no-new-privileges`, the engine's
  seccomp profile (Core refuses an engine without seccomp), CPU, memory, pids and open-file limits,
  and gVisor `runsc` when the engine has it. Its only process is `sleep <ttl>` with `AutoRemove`, so
  it goes away even when Core is down. Every command runs under `timeout -s KILL`. This provider
  takes no egress allowlist: the engine alone cannot hold a container to a list of hosts.
- **opensandbox**: the official SDK against an OpenSandbox server (`CORE_SANDBOX_DOMAIN`). Each
  sandbox gets its own network policy, deny by default, with allow rules only for the hosts the
  caller asked for. The server must run its egress sidecar in `dns+nft` mode so the rules hold for
  IP addresses as well as names.
- `CORE_SANDBOX_EGRESS_ALLOW` (domains, `*.domain`, IPs, CIDRs) is the ceiling: a request for any
  other host is refused before a sandbox exists.
- The API (`/platform/v1/sandboxes`, one-shot `/sandboxes/run`) enforces per-org limits on live
  sandboxes, monthly seconds per org and product (`core:sandbox_seconds`, else
  `CORE_SANDBOX_MONTHLY_SECONDS`), TTLs, output and file sizes, and audits every create, exec and
  stop. A scheduler job ends expired sandboxes.

## Consequences

- Development and CI run real sandboxes on the local Docker engine. Code that needs the network
  needs OpenSandbox.
- An agent asking for network access is an `outward` action (ADR 0006).
- Agent tokens cannot ask the REST API for egress at all: agents go through `core.run_code`, where
  the approval applies.
