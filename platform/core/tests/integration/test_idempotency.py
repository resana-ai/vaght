"""Idempotency-Key on Core's writes, as draft-ietf-httpapi-idempotency-key-header asks: a key
answers one request. The same request again replays the answer; the key with another request is
422 ``idempotency_key_reused``; the key while its first request is still running is 409."""

import asyncio
import json
import secrets

import pytest
from harness import Core, new_org, service, sign_up
from httpx import Response
from sqlalchemy import func, select, text

from resana_core.idempotency import KeyReusedError
from resana_core.models import Approval, IdempotencyRecord, Message, Notification
from resana_core.services import comms

V1 = "/platform/v1"


async def test_a_key_answers_one_request(core: Core) -> None:
    owner = await sign_up(core, "Keyed Owner")
    org = await new_org(core, owner, f"Keyed {secrets.token_hex(3)}")
    pazira = await service(core, "pazira-api", org)
    key = secrets.token_hex(8)
    body = {
        "recipient": {"user_id": owner.user_id},
        "data": {"title": "Once only", "n": 1},
        "channels": ["in_app"],
    }

    first = await core.http.post(
        f"{V1}/notifications", json=body, headers={**pazira, "Idempotency-Key": key}
    )
    assert first.status_code == 202, first.text
    assert "Idempotent-Replayed" not in first.headers

    # the same request, spaced and ordered otherwise, is the same request: its answer again
    reordered = {"channels": ["in_app"], "data": {"n": 1, "title": "Once only"}, **body}
    again = await core.http.post(
        f"{V1}/notifications",
        content=json.dumps(reordered, indent=2, ensure_ascii=False),
        headers={**pazira, "Idempotency-Key": key, "Content-Type": "application/json"},
    )
    assert again.status_code == 202, again.text
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first.json()

    # the key with another body, or in another org, is another request
    changed = await core.http.post(
        f"{V1}/notifications",
        json={**body, "data": {"title": "A different notice", "n": 2}},
        headers={**pazira, "Idempotency-Key": key},
    )
    assert changed.status_code == 422, changed.text
    assert changed.json()["type"].endswith("idempotency_key_reused")
    elsewhere = await new_org(core, owner, f"Keyed elsewhere {secrets.token_hex(3)}")
    moved = await core.http.post(
        f"{V1}/notifications",
        json=body,
        headers={**pazira, "X-Resana-Org": elsewhere, "Idempotency-Key": key},
    )
    assert moved.status_code == 422, moved.text

    async with core.rt.sessionmaker() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == owner.user_id, Notification.title == "Once only")
        )
    assert count == 1

    # another product's keys are its own
    fori = await service(core, "fori-api", org)
    theirs = await core.http.post(
        f"{V1}/notifications", json=body, headers={**fori, "Idempotency-Key": key}
    )
    assert theirs.status_code == 202, theirs.text
    assert "Idempotent-Replayed" not in theirs.headers


async def test_a_failed_request_frees_its_key(core: Core) -> None:
    owner = await sign_up(core, "Keyed Retry")
    org = await new_org(core, owner, f"Keyed retry {secrets.token_hex(3)}")
    pazira = await service(core, "pazira-api", org)
    headers = {**pazira, "Idempotency-Key": secrets.token_hex(8)}
    nobody = await core.http.post(
        f"{V1}/notifications",
        json={"recipient": {"user_id": "usr_nobody"}, "data": {"title": "x"}},
        headers=headers,
    )
    assert nobody.status_code == 404, nobody.text
    fixed = await core.http.post(
        f"{V1}/notifications",
        json={"recipient": {"user_id": owner.user_id}, "data": {"title": "x"}},
        headers=headers,
    )
    assert fixed.status_code == 202, fixed.text
    assert "Idempotent-Replayed" not in fixed.headers


async def test_a_key_still_being_answered_is_409(core: Core) -> None:
    """A deletion request writes to Core's audit chain, which it takes a Postgres lock on; while
    this test holds that lock, the first request is still running."""
    person = await sign_up(core, "Keyed Leaver")
    headers = {
        "Authorization": f"Bearer {person.token}",
        "Idempotency-Key": secrets.token_hex(8),
    }
    leave = {"kind": "delete"}
    async with core.rt.sessionmaker() as hold, hold.begin():
        await hold.execute(text("SELECT pg_advisory_xact_lock(hashtext('audit:core'))"))
        first = asyncio.create_task(core.http.post(f"{V1}/me/dsr", json=leave, headers=headers))
        for _ in range(100):
            async with core.rt.sessionmaker() as look:
                running = await look.scalar(
                    select(IdempotencyRecord.state).where(
                        IdempotencyRecord.key == headers["Idempotency-Key"]
                    )
                )
            if running == "running":
                break
            await asyncio.sleep(0.05)
        assert running == "running"
        busy = await core.http.post(f"{V1}/me/dsr", json=leave, headers=headers)
        assert busy.status_code == 409, busy.text
        assert busy.json()["type"].endswith("idempotency_key_in_flight")
        other = await core.http.post(f"{V1}/me/dsr", json={"kind": "access"}, headers=headers)
        assert other.status_code == 422, other.text
        assert not first.done()
    done = await first
    assert done.status_code == 202, done.text
    replay = await core.http.post(f"{V1}/me/dsr", json=leave, headers=headers)
    assert replay.status_code == 202
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert replay.json() == done.json()


async def test_a_message_key_names_one_message(core: Core) -> None:
    """Two recipients under one key: the second is refused, not dropped as the first's repeat."""
    owner = await sign_up(core, "Keyed Sender")
    org = await new_org(core, owner, f"Keyed Sender {secrets.token_hex(3)}")
    fori = await service(core, "fori-api", org)
    key = secrets.token_hex(8)
    sara, reza = (f"{name}.{secrets.token_hex(3)}@resana.test" for name in ("sara", "reza"))

    async def send(to: str, body: str = "Your interview is on Monday at 10") -> Response:
        return await core.http.post(
            f"{V1}/messages",
            json={"channel": "email", "to": to, "subject": "Interview", "body": body},
            headers={**fori, "Idempotency-Key": key},
        )

    first = await send(sara)
    assert first.status_code == 202, first.text
    again = await send(sara)
    assert again.status_code == 202, again.text
    assert again.json()["id"] == first.json()["id"]
    for refused in (await send(reza), await send(sara, "Your interview moved to Tuesday")):
        assert refused.status_code == 422, refused.text
        assert refused.json()["type"].endswith("idempotency_key_reused")
    async with core.rt.sessionmaker() as session:
        (sent,) = await session.scalars(
            select(Message).where(Message.idempotency_key.endswith(f":{key}"))
        )
        assert (sent.id, sent.recipient) == (first.json()["id"], sara)

    # a caller inside Core gets the same refusal (and Core logs it as an error)
    async with core.rt.sessionmaker() as session, session.begin():
        with pytest.raises(KeyReusedError):
            await comms.enqueue(
                session,
                product=sent.product,
                channel="email",
                to=reza,
                subject="Interview",
                body="Your interview is on Monday at 10",
                org_id=org,
                idempotency_key=sent.idempotency_key,
            )


async def test_an_agent_run_or_approval_key_names_one_request(core: Core) -> None:
    """POST /agents/runs and POST /approvals: the same request again is the first run or approval;
    another one under the key is refused, not answered with the first."""
    owner = await sign_up(core, "Keyed Agent Owner")
    org = await new_org(core, owner, f"Keyed Agents {secrets.token_hex(3)}")
    niroo = await service(core, "niroo-api")
    pazira = await service(core, "pazira-api", org)

    run = {"agent": "niroo", "subject": f"user:{owner.user_id}", "tenant": org}
    key = {"Idempotency-Key": f"run-{secrets.token_hex(4)}"}
    started = await core.http.post(f"{V1}/agents/runs", json=run, headers={**niroo, **key})
    assert started.status_code == 201, started.text
    again = await core.http.post(f"{V1}/agents/runs", json=run, headers={**niroo, **key})
    assert again.status_code == 200, again.text
    assert again.json()["id"] == started.json()["id"]
    other = await core.http.post(
        f"{V1}/agents/runs", json={**run, "title": "Another run"}, headers={**niroo, **key}
    )
    assert other.status_code == 422, other.text
    assert other.json()["type"].endswith("idempotency_key_reused")

    approval = {
        "agent": "pazira.assistant",
        "subject": owner.user_id,
        "action": "pazira.complete_probation_review",
        "payload": {"hire_id": "hire_9", "result": "pass"},
        "requested_by": owner.user_id,
        "org_id": org,
    }
    key = {"Idempotency-Key": f"probation-{secrets.token_hex(4)}"}
    asked = await core.http.post(f"{V1}/approvals", json=approval, headers={**pazira, **key})
    assert asked.status_code == 201, asked.text
    again = await core.http.post(f"{V1}/approvals", json=approval, headers={**pazira, **key})
    assert again.status_code == 200, again.text
    assert again.json()["id"] == asked.json()["id"]
    changed = {**approval, "payload": {"hire_id": "hire_9", "result": "fail"}}
    other = await core.http.post(f"{V1}/approvals", json=changed, headers={**pazira, **key})
    assert other.status_code == 422, other.text
    assert other.json()["type"].endswith("idempotency_key_reused")
    async with core.rt.sessionmaker() as session:
        made = await session.scalar(
            select(func.count()).select_from(Approval).where(Approval.org_id == org)
        )
    assert made == 1
