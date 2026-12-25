#!/usr/bin/env bash
# Install the platform chart on the kind cluster from kind/cluster.yaml:
#   ingress-nginx, CoreDNS rewrite of *.resana.localhost to the ingress (so pods reach the public
#   issuer URLs too), then the resana-hire chart. Pass --load to side-load images from the local
#   Docker daemon (air-gapped clusters, or images you built yourself).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLUSTER="${KIND_CLUSTER:-resana-hire}"
NS="${RESANA_NAMESPACE:-resana-hire}"
DOMAIN="${RESANA_DOMAIN:-resana.localhost}"

if [[ "${1:-}" == "--load" ]]; then
  helm template rh "$HERE/helm/resana-hire" --set domain="$DOMAIN" |
    awk '/image: /{gsub(/"/,"",$2); print $2}' | sort -u | while read -r image; do
      docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
      kind load docker-image "$image" --name "$CLUSTER"
    done
fi

kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.13.3/deploy/static/provider/kind/deploy.yaml
kubectl -n ingress-nginx rollout status deploy/ingress-nginx-controller --timeout=180s

kubectl -n kube-system get configmap coredns -o json |
  python3 -c "
import json, sys
cm = json.load(sys.stdin)
rule = 'rewrite name regex (.*)\\\\.${DOMAIN//./\\\\.} ingress-nginx-controller.ingress-nginx.svc.cluster.local answer auto'
if rule not in cm['data']['Corefile']:
    cm['data']['Corefile'] = cm['data']['Corefile'].replace('ready\n', 'ready\n    ' + rule + '\n', 1)
print(json.dumps(cm))" | kubectl apply -f -
kubectl -n kube-system rollout restart deploy/coredns

helm upgrade --install resana-hire "$HERE/helm/resana-hire" -n "$NS" --create-namespace \
  --set domain="$DOMAIN" --set secrets.openrouterApiKey="${OPENROUTER_API_KEY:-}" --wait --timeout 15m
kubectl -n "$NS" get pods
