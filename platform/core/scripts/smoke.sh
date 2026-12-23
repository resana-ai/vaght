#!/usr/bin/env bash
# Build Core, start the whole compose stack on free ports, check every role and run tests/smoke
# against it (one test runs a product process in a python container on the stack's network), then
# remove the stack and its volumes, whatever happened.
#
#   scripts/smoke.sh                                   # or: make smoke
#   MIRROR=mirror.gcr.io CA_BUNDLE=/path/ca.pem CORE_CA_FILE=/path/ca.pem scripts/smoke.sh
#
# CA_BUNDLE is trusted while building the image and CORE_CA_FILE at runtime (compose.ca.yaml), for
# networks behind a TLS-intercepting proxy. COMPOSE_PROJECT_NAME defaults to a unique name.
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-core-smoke-$(openssl rand -hex 3)}"
free_port() {
  python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'
}
CORE_PORT="$(free_port)"
POSTGRES_PORT="$(free_port)"
KAFKA_PORT="$(free_port)"
VALKEY_PORT="$(free_port)"
MAILPIT_PORT="$(free_port)"
MINIO_PORT="$(free_port)"
CORE_INBOUND_SMTP_PORT="$(free_port)"
export CORE_PORT POSTGRES_PORT KAFKA_PORT VALKEY_PORT MAILPIT_PORT MINIO_PORT CORE_INBOUND_SMTP_PORT
export CORE_PUBLIC_URL="http://127.0.0.1:${CORE_PORT}"
CORE_SECRET_KEY="$(openssl rand -hex 32)"
export CORE_SECRET_KEY

compose=(docker compose -p "$COMPOSE_PROJECT_NAME" -f compose.yaml)
if [[ -n "${CORE_CA_FILE:-}" ]]; then
  compose+=(-f compose.ca.yaml)
fi

finish() {
  status=$?
  if [[ $status -ne 0 ]]; then
    "${compose[@]}" ps -a || true
    "${compose[@]}" logs --no-color --tail 80 core-migrate core core-worker core-scheduler core-agents || true
  fi
  "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap finish EXIT
trap 'exit 143' TERM INT

echo "smoke: building and starting $COMPOSE_PROJECT_NAME (Core on $CORE_PUBLIC_URL)"
"${compose[@]}" up --build --detach --wait --wait-timeout "${SMOKE_WAIT_SECONDS:-600}"

probe() {  # probe <service> <port>: the role's own /readyz, from inside its container
  "${compose[@]}" exec -T "$1" python -c "
import json, sys, urllib.request
body = json.load(urllib.request.urlopen('http://127.0.0.1:$2/readyz', timeout=5))
print('smoke: $1 ready', json.dumps(body, sort_keys=True))
sys.exit(0 if body.get('status') == 'ok' else 1)"
}
probe core 8080
probe core-worker 8019
probe core-agents 8029
for _ in $(seq 1 60); do
  if probe core-scheduler 8020 | grep -q '"role": "leader"'; then
    leader=1
    break
  fi
  sleep 1
done
if [[ -z "${leader:-}" ]]; then
  echo "smoke: the scheduler never became leader" >&2
  exit 1
fi
echo "smoke: core-scheduler leads"

CORE_SMOKE_URL="$CORE_PUBLIC_URL" \
CORE_SMOKE_MAILPIT="http://127.0.0.1:${MAILPIT_PORT}" \
CORE_SMOKE_KAFKA="127.0.0.1:${KAFKA_PORT}" \
CORE_SMOKE_NETWORK="${COMPOSE_PROJECT_NAME}_default" \
CORE_SMOKE_PRODUCT_IMAGE="${MIRROR:-docker.io}/library/python:3.13-slim" \
  uv run pytest tests/smoke -q -p no:cacheprovider
echo "smoke: passed"
