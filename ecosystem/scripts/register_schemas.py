"""Register every product's CloudEvents JSON Schemas in the Redpanda schema registry.

    python3 scripts/register_schemas.py [--registry URL] <product checkout>...
    bin/resana-hire schemas                       (the checkouts next to this one)

Each contracts/events/<type>.json becomes the subject <type> with schemaType JSON: one topic per
<product>.<entity> carries several event types, so subjects follow the record name (the
CloudEvents type), not the topic. Registering an unchanged schema returns its existing id; a
change the subject's compatibility rule rejects fails the run. Redpanda Console shows them.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

CONTENT_TYPE = "application/vnd.schemaregistry.v1+json"


def register(opener: urllib.request.OpenerDirector, registry: str, path: Path) -> int:
    schema = json.loads(path.read_text(encoding="utf-8"))
    body = json.dumps({"schemaType": "JSON", "schema": json.dumps(schema, ensure_ascii=False)})
    request = urllib.request.Request(  # noqa: S310 - main() allows http(s) only
        f"{registry.rstrip('/')}/subjects/{path.stem}/versions",
        data=body.encode("utf-8"),
        headers={"Content-Type": CONTENT_TYPE, "Accept": CONTENT_TYPE},
        method="POST",
    )
    with opener.open(request, timeout=15) as response:
        return int(json.load(response)["id"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--registry",
        default=os.environ.get("SCHEMA_REGISTRY_URL", "http://localhost:18081"),
        help="schema registry URL (default: the stack's Redpanda on localhost:18081)",
    )
    parser.add_argument("checkouts", nargs="+", help="product checkouts with contracts/events")
    args = parser.parse_args()
    if not args.registry.startswith(("http://", "https://")):
        print(f"the schema registry must be an http(s) URL, not {args.registry!r}")
        return 2
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    registered = failed = 0
    for checkout in args.checkouts:
        paths = sorted(Path(checkout, "contracts", "events").glob("*.json"))
        print(f"{checkout}: {len(paths)} event schemas")
        for path in paths:
            try:
                schema_id = register(opener, args.registry, path)
            except urllib.error.HTTPError as exc:
                failed += 1
                print(f"  ✗ {path.stem}: HTTP {exc.code} {exc.read().decode()[:300]}")
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"  ✗ the schema registry at {args.registry} is not reachable: {exc}")
                return 2
            else:
                registered += 1
                print(f"  ✓ {path.stem} (id {schema_id})")
    print(f"{registered} schemas registered, {failed} refused")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
