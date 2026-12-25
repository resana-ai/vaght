"""Data-subject requests must be answerable and directed to this product before any effect."""

from typing import Any

import pytest

from vaght_api.events.handlers import on_dsr_requested
from vaght_api.platform.http import valid_identifier


def test_current_and_legacy_request_identifiers() -> None:
    for ref in ("dsrr_test", "dsr_1", "legacy:2026-12.4"):
        assert valid_identifier(ref)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["access", "delete"])
@pytest.mark.parametrize(
    ("ref", "products"),
    [
        (None, ["vaght"]),
        (12, ["vaght"]),
        ("", ["vaght"]),
        ("..", ["vaght"]),
        ("part/other", ["vaght"]),
        ("query?x", ["vaght"]),
        ("ref#field", ["vaght"]),
        ("a%20b", ["vaght"]),
        ("dsrr_test", []),
        ("dsrr_test", ["unrelated"]),
        ("dsrr_test", "vaght"),
        ("dsrr_test", None),
    ],
)
async def test_skips_unaddressed_or_unreportable_request_before_any_work(
    kind: str, ref: object, products: object
) -> None:
    # Deliberately no database or service adapter. Touching either must fail this check.
    unused: Any = object()
    data = {
        "dsr_id": ref,
        "kind": kind,
        "products": products,
        "subject": {"user_id": "usr_demo", "emails": ["demo@example.test"]},
    }
    await on_dsr_requested(unused, unused, {"type": "core.dsr.requested", "data": data})
