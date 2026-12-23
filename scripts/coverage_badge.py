"""Turn coverage.xml into a shields.io endpoint JSON (README coverage badge, handbook §19.2)."""

import json
import sys
import xml.etree.ElementTree as ET

COPPER, GREEN, RED = "FF9A4D", "16A34A", "FF5C47"


def main(path: str = "coverage.xml") -> None:
    rate = float(ET.parse(path).getroot().get("line-rate", "0"))  # noqa: S314
    percent = round(rate * 100)
    color = GREEN if percent >= 85 else COPPER if percent >= 70 else RED
    badge = {"schemaVersion": 1, "label": "coverage", "message": f"{percent}%", "color": color}
    badge |= {"labelColor": "0B1020", "style": "flat-square"}
    print(json.dumps(badge))


if __name__ == "__main__":
    main(*sys.argv[1:])
