#!/usr/bin/env bash
# Print an access token for a demo persona from the compose stack's mock "Sign in with Resana".
# Usage: scripts/dev-token.sh [admin|member|…]   (the persona becomes the token's subject)
# A person's token, as the console's users get when they sign in: staff routes refuse service
# tokens. It is requested from inside the compose network so its issuer matches what the API expects.
set -euo pipefail
persona=${1:-admin}
docker compose exec -T api python -c "
import json, sys, urllib.parse, urllib.request
body = urllib.parse.urlencode({'grant_type': 'password', 'username': sys.argv[1], 'password': 'dev', 'client_id': 'vaght-manager', 'client_secret': 'dev', 'scope': 'openid'}).encode()
print(json.load(urllib.request.urlopen('http://oidc:8080/resana/token', body))['access_token'])
" "$persona"
