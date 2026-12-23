# 0009. An agent run is one trace, sent over OTLP to any backend

Status: accepted

## Context

A Core agent run can last days. It waits for approvals, a different worker may pick it up after
each wait, and a worker that dies hands it to another one through the lease. Tracing each worker
turn as its own trace would scatter one run across many unrelated traces. Nothing would tie a model
call before an approval to the tool call after it. Keeping one span open for the whole run is not
possible either, because no process lives as long as the run.

Operators also asked for two views of the same data: Grafana and Tempo for latency and errors next
to the Prometheus metrics, and Langfuse for model generations, cost and tool calls. Core should not
depend on either vendor's SDK.

## Decision

- Core emits OpenTelemetry spans with the GenAI semantic conventions (`gen_ai.*`) and exports
  them over OTLP/HTTP to `CORE_OTEL_ENDPOINT`. A collector fans them out to Tempo and to Langfuse's
  OTLP endpoint. Without an endpoint, nothing is exported and nothing changes.
- A run gets a random trace id when it is created (`agent_runs.trace_id`, shown as `trace_id` in
  the run view). The id of its root span is derived from the run id.
- Every worker turn is an `agent_turn <agent>` span whose parent is that root, named through a
  remote span context. The turn's model calls (`chat <model>`) and tool calls
  (`execute_tool <product>.<tool>`) are its children. Any worker, at any time, puts its turn in the
  same trace.
- The root span, `invoke_agent <agent>`, is exported once, when the run ends, with the run's
  creation time as its start and its status, reason and usage as attributes. A run that ends in a
  worker turn exports its root after that turn has committed, so the root covers it. A turn that
  fails exports no root. Runs that end through the API (cancel, erasure) export it at once.
- Prompts and answers stay out of spans unless `CORE_AI_TRACE_CONTENT=true`, and then only the
  masked text that was sent to the model.
- The compose profile `observability` runs the collector, Tempo, Prometheus, Grafana (with the data
  sources and an AI-layer dashboard provisioned) and a self-hosted Langfuse.

## Consequences

- One run is one trace in Tempo and one trace in Langfuse, whatever the approvals and workers in
  between. Its id is on the run, so support finds it from the run.
- While a run is open, its turns appear in Tempo under a root that is not there yet, and backends
  show the trace as incomplete until the run ends. A run that never ends (its rows deleted by
  hand) leaves its turns without a root.
- A trace id stored before the tracing change is missing. Such runs get one derived from the run id.
- The ids come from Core, so a backend never has to join traces by a run attribute. The cost is a
  custom id generator on Core's tracer provider, which uses random ids for every other span.
- `tests/integration/test_agent_traces.py` checks the shape against a real Tempo with the profile's
  config: one trace for a run across an approval, turns under the root, and tool calls under the
  turns.
