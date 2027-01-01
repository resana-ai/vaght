#!/usr/bin/env bash
# Exercise the image addressed by the immutable receipt on its native runner.
# The standalone server and its probe communicate only over container loopback.
set -euo pipefail
: "${REFERENCE:?missing digest reference}" "${ARCH:?missing architecture}"
[[ "$REFERENCE" =~ ^ghcr\.io/[a-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]]
[[ "$ARCH" == amd64 || "$ARCH" == arm64 ]]
docker pull --platform "linux/$ARCH" "$REFERENCE"
container="$(docker run -d --network none --platform "linux/$ARCH" "$REFERENCE")"
trap 'docker rm -f "$container" > /dev/null' EXIT
docker exec -i -e "EXPECTED_ARCH=$ARCH" "$container" node - <<'NODE'
const assert = require("node:assert/strict");
const { setTimeout: pause } = require("node:timers/promises");

async function check() {
  assert.equal(process.arch, process.env.EXPECTED_ARCH === "arm64" ? "arm64" : "x64");
  const url = "http://127.0.0.1:3000/api/healthz";
  for (let attempt = 0; attempt < 45; attempt++) {
    const response = await fetch(url, { redirect: "error", signal: AbortSignal.timeout(2500) }).catch(() => null);
    if (response) {
      assert.equal(response.status, 200);
      assert.equal((await response.json()).status, "ok");
      console.log("Native HTTP check passed on " + process.arch);
      return;
    }
    await pause(500);
  }
  throw new Error("Standalone server did not respond on loopback");
}
check().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
NODE
