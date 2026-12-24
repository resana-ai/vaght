"""The scheduler role on real Postgres: one leader at a time, failover when the leader's session
ends, and the timed jobs doing their work (outreach steps, expired contact requests, cleanup,
backlog gauges)."""

import asyncio
import secrets
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from harness import Core, new_org, service, sign_up
from prometheus_client import REGISTRY
from sqlalchemy import select

from resana_core.models import ContactRequest, Enrollment, Message, OneTimeCode
from resana_core.workers import scheduler

pytestmark = pytest.mark.integration

V1 = "/platform/v1"
ALWAYS = {"hours": "00:00-23:59", "closed_weekdays": [], "skip_holidays": False}


@pytest.fixture
def quick(core: Core, monkeypatch: pytest.MonkeyPatch) -> Core:
    """Short scheduler intervals for this test, and no OpenRouter catalog sync."""
    for name, value in {
        "scheduler_standby_seconds": 0.2,
        "scheduler_outreach_seconds": 0.2,
        "scheduler_contact_requests_seconds": 0.2,
        "scheduler_cleanup_seconds": 0.2,
        "scheduler_backlog_seconds": 0.2,
        "ai_catalog_refresh_hours": 0.0,
    }.items():
        monkeypatch.setattr(core.rt.settings, name, value)
    return core


class Replica:
    def __init__(self, core: Core) -> None:
        self.stop = asyncio.Event()
        self.state: dict[str, Any] = {}
        self.task = asyncio.create_task(scheduler.elect(core.rt, self.stop, self.state))

    @property
    def role(self) -> str | None:
        info = self.state.get("info") or {}
        return info.get("role")

    async def halt(self) -> None:
        self.stop.set()
        await asyncio.wait_for(self.task, timeout=10)


@pytest.fixture
async def replicas(quick: Core) -> AsyncIterator[Callable[[], Replica]]:
    made: list[Replica] = []

    def start() -> Replica:
        made.append(Replica(quick))
        return made[-1]

    yield start
    for replica in made:
        await replica.halt()


async def _until(check: Callable[[], bool], what: str, seconds: float = 10) -> None:
    for _ in range(int(seconds / 0.05)):
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting until {what}")


def _dsn(core: Core) -> str:
    return core.rt.settings.database_url.replace("postgresql+asyncpg://", "postgresql://")


async def test_one_leader_and_failover(quick: Core, replicas: Callable[[], Replica]) -> None:
    first = replicas()
    await _until(lambda: first.role == "leader", "the first replica leads")
    second = replicas()
    await _until(lambda: second.state.get("ready") is True, "the second replica is ready")
    await asyncio.sleep(1)
    assert (first.role, second.role) == ("leader", "standby")

    await first.halt()
    await _until(lambda: second.role == "leader", "the standby takes over")

    connection = await asyncpg.connect(_dsn(quick))
    try:
        killed = await connection.fetchval(
            "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
            " WHERE application_name = $1",
            scheduler.APPLICATION_NAME,
        )
    finally:
        await connection.close()
    assert killed == 1
    await _until(lambda: second.role == "standby", "the leader notices its lock is gone")
    await _until(lambda: second.role == "leader", "the leader is elected again")


async def test_the_leader_runs_the_timed_jobs(quick: Core, replicas: Callable[[], Replica]) -> None:
    owner = await sign_up(quick, "Scheduled Recruiter")
    org = await new_org(quick, owner, "Scheduled Agency")
    ahanroba = await service(quick, "ahanroba-api", org)
    candidate = f"scheduled.{secrets.token_hex(3)}@resana.test"
    made = await quick.http.post(
        f"{V1}/sequences",
        json={
            "ref": f"scheduled-{secrets.token_hex(3)}",
            "sender": {"display_name": "Ahanroba Talent", "daily_cap": 100},
            "send_window": ALWAYS,
            "steps": [{"channel": "email", "subject": "Hello", "body": "A role for you?"}],
            "enrollments": [{"ref": "cand-s", "to": {"email": candidate}}],
        },
        headers={**ahanroba, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert made.status_code == 201, made.text
    enrollment_id = made.json()["enrollments"][0]["enrollment_id"]

    talent = await sign_up(quick, "Scheduled Talent")
    profile = await quick.http.put(
        f"{V1}/me/network-profile",
        json={"headline": "Data engineer", "skills": ["SQL"], "discoverable": True},
        headers=talent.auth(),
    )
    assert profile.status_code == 200, profile.text
    asked = await quick.http.post(
        f"{V1}/messages",
        json={
            "channel": "resana_chat",
            "to": {"profile_id": profile.json()["id"]},
            "body": "Would you talk to us?",
            "ref": "talent-s",
        },
        headers={**ahanroba, "Idempotency-Key": secrets.token_hex(8)},
    )
    assert asked.status_code == 202, asked.text
    request_id = asked.json()["request_id"]

    stale = f"stale-{secrets.token_hex(4)}"
    async with quick.rt.sessionmaker() as session, session.begin():
        request = await session.get(ContactRequest, request_id)
        assert request is not None
        request.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.add(
            OneTimeCode(
                id=stale,
                purpose="login",
                destination_hash="0" * 64,
                channel="email",
                code_hash="0" * 64,
                created_at=datetime.now(UTC) - timedelta(days=3),
                expires_at=datetime.now(UTC) - timedelta(days=2),
            )
        )

    leader = replicas()
    await _until(lambda: leader.role == "leader", "the replica leads")

    async def done() -> tuple[str | None, int, str | None, bool]:
        async with quick.rt.sessionmaker() as session:
            request = await session.get(ContactRequest, request_id)
            enrollment = await session.get(Enrollment, enrollment_id)
            sent = await session.scalar(
                select(Message.id).where(Message.enrollment_id == enrollment_id).limit(1)
            )
            return (
                request.status if request else None,
                1 if sent else 0,
                enrollment.status if enrollment else None,
                await session.get(OneTimeCode, stale) is None,
            )

    for _ in range(200):
        state = await done()
        if state == ("expired", 1, "completed", True):
            break
        await asyncio.sleep(0.05)
    assert state == ("expired", 1, "completed", True)

    await _until(
        lambda: REGISTRY.get_sample_value("core_backlog", {"queue": "agent_runs"}) is not None,
        "the backlog is measured",
    )
    for job in ("outreach", "contact_requests", "cleanup", "backlog"):
        runs = REGISTRY.get_sample_value(
            "core_scheduler_job_runs_total", {"task": job, "outcome": "ok"}
        )
        assert (runs or 0) >= 1, job
    assert REGISTRY.get_sample_value("core_scheduler_leader") == 1
