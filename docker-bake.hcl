# docker buildx bake: every image of the product, multi-arch, with SBOM and provenance.
# Native CI exports each Next image by digest before assigning the joint version tag.
variable "NATIVE_BY_DIGEST" { default = "false" }
variable "TAG" { default = "dev" }
variable "REGISTRY" { default = "ghcr.io/resana-ai/vaght" }
variable "MIRROR" { default = "docker.io" }

group "default" { targets = ["api", "sync", "web"] }

target "_python" {
  dockerfile = "deploy/docker/python.Dockerfile"
  platforms  = ["linux/amd64", "linux/arm64"]
  attest     = ["type=provenance,mode=max", "type=sbom"]
  args       = { MIRROR = MIRROR }
}

target "_next" {
  dockerfile = "deploy/docker/next.Dockerfile"
  platforms  = ["linux/amd64", "linux/arm64"]
  attest     = ["type=provenance,mode=max", "type=sbom"]
  args       = { MIRROR = MIRROR }
}

# vaght-api: REST /v1, the MCP server at /mcp/, the outbox relay, the event consumer and every
# scheduled job (python -m vaght_api, vaght_api.events.relay, vaght_api.jobs.<name>)
target "api" {
  inherits = ["_python"]
  args     = { APP = "api" }
  tags     = ["${REGISTRY}/api:${TAG}"]
}

# vaght-sync: calendar busy refresh, event writes, conflicts (python -m vaght_sync)
target "sync" {
  inherits = ["_python"]
  args     = { APP = "sync" }
  tags     = ["${REGISTRY}/sync:${TAG}"]
}

# vaght-web: the booking pages, the dashboard and the ops area (Next.js standalone)
target "web" {
  inherits = ["_next"]
  args     = { APP = "web" }
  tags     = NATIVE_BY_DIGEST == "true" ? [] : ["${REGISTRY}/web:${TAG}"]
}
