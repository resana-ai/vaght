"""Every event Core emitted matches its published contract, and Core serves its contracts.

The file name sorts last, so the check runs after the rest of the integration suite and reads
every event the suite made Core emit. It makes a few itself (a new account and org), so a run of
this file alone checks something too.
"""

import json
from collections import defaultdict

from harness import Core, new_org, sign_up
from jsonschema import Draft202012Validator
from sqlalchemy import select

from resana_core.models import OutboxEvent
from resana_core.tools.check_event_contracts import BASE, CORE_DIR, FORMATS, core_registry


async def test_every_event_core_emitted_matches_its_contract(core: Core) -> None:
    await new_org(core, await sign_up(core, "Contract Checker"), "Contracts Org")
    async with core.rt.sessionmaker() as session:
        payloads = (
            await session.scalars(select(OutboxEvent.payload).order_by(OutboxEvent.id))
        ).all()
    assert {"core.user.created", "core.org.created"} <= {p.get("type") for p in payloads}
    registry = core_registry()
    validators: dict[str, Draft202012Validator] = {}
    wrong: dict[str, list[str]] = defaultdict(list)
    for event in payloads:
        event_type = str(event.get("type"))
        if event_type not in validators:
            contract = CORE_DIR / f"{event_type}.json"
            if not contract.is_file():
                wrong[event_type].append("no contract")
                continue
            validators[event_type] = Draft202012Validator(
                registry.contents(f"{BASE}{event_type}.json"),
                registry=registry,
                format_checker=FORMATS,
            )
        for error in validators[event_type].iter_errors(event):
            where = "/".join(str(p) for p in error.absolute_path)
            wrong[event_type].append(f"{event.get('id')} /{where}: {error.message}")
    assert not wrong, json.dumps({t: problems[:3] for t, problems in wrong.items()}, indent=1)


async def test_core_serves_its_contracts_at_their_ids(core: Core) -> None:
    answer = await core.http.get("/contracts/events/core.message.failed.json")
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("application/schema+json")
    schema = answer.json()
    assert schema["$id"] == f"{BASE}core.message.failed.json"
    assert schema == json.loads((CORE_DIR / "core.message.failed.json").read_text("utf-8"))
    envelope = await core.http.get("/contracts/events/cloudevent.json")
    assert envelope.json()["$id"] == f"{BASE}cloudevent.json"

    missing = await core.http.get("/contracts/events/core.nothing.happened.json")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    outside = await core.http.get("/contracts/events/..%2F..%2Fsettings.py")
    assert outside.status_code in (404, 422)
    assert "BaseSettings" not in outside.text
