# 0006. `core.run_code` is `read` without a network and `outward` with one, decided at call time

Status: accepted

## Context

`core.run_code` runs code in a sandbox. Without a network its only effects are its output and the
sandbox's own disk, which disappears, so it was classed `read`: no approval for analytics or
grading. Once a sandbox can reach hosts, the same tool can post data anywhere those hosts accept it.
A static class has to be wrong for one of the two cases.

## Decision

- A Core tool may carry a classifier: `classify(runtime, arguments) -> class`. The gateway calls it
  for every call, before the policy check, and uses the class it returns for the policy, the
  approval, the tool-call row and the ledger.
- `core.run_code` takes an optional `egress` list. Without one, or with an empty one, the call is
  `read`. With any host the call is `outward`, so it waits for a person under every autonomy mode
  except autonomous-within-limits within its cap, like any other outward tool. A playbook step that
  asks for egress is classed the same way.
- The hosts are checked when the class is decided: a host outside `CORE_SANDBOX_EGRESS_ALLOW`, a
  value that is not a domain, IP or CIDR, or any egress on a provider without a network (Docker)
  fails the call before any approval is asked for.
- The tool's MCP annotations say `openWorldHint: true` and `readOnlyHint: false`, and its listed
  class stays `read`, the class of the common case. Clients learn the real class from the call's
  result.

## Consequences

- Network access from code is approved per call, with the host list in the approval's payload.
- The class rule is tested both ways: without egress the code runs at once; with egress it waits
  for the approval, then reaches only the approved host.
