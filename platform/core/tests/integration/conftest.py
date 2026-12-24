"""The real Core service on a real port, over real Postgres, Valkey, Mailpit and Dex containers,
and a second one over MinIO and Redpanda for the tests that need object storage and Kafka."""

import asyncio
import base64
import contextlib
import inspect
import json
import os
import secrets
import sys
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import asyncpg
import bcrypt
import httpx
import pytest
import stack as platform_stack
import uvicorn
from aiokafka.errors import KafkaError
from alembic import command
from alembic.config import Config
from harness import (
    INTERNAL,
    MIRROR,
    ROOT,
    S3_BUCKET,
    SMS_CALLBACK_SECRET,
    STAFF_EMAIL,
    STAFF_SCOPE,
    Core,
    Dex,
    IdpPerson,
    Mailpit,
    Person,
    free_port,
    sign_up,
)
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.engine import make_url
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from resana_core import registry
from resana_core.kit.bus import KafkaPublisher, ensure_topics
from resana_core.kit.events import CORE_EVENT_TOPICS, DEAD_LETTER_TOPIC
from resana_core.main import create_app
from resana_core.models import AiCall
from resana_core.runtime import Runtime
from resana_core.settings import Settings

pytestmark = pytest.mark.integration

HERE = Path(__file__).parent


@pytest.fixture(scope="session")
def postgres() -> Iterator[str]:
    with PostgresContainer(
        f"{MIRROR}/library/postgres:18-alpine",
        username="core",
        password="core",
        dbname="core",
        driver="asyncpg",
    ) as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def valkey() -> Iterator[str]:
    container = (
        DockerContainer(f"{MIRROR}/valkey/valkey:9-alpine")
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections"))
    )
    with container:
        host = container.get_container_host_ip()
        yield f"redis://{host}:{container.get_exposed_port(6379)}/0"


@pytest.fixture(scope="session")
def mailpit() -> Iterator[Mailpit]:
    container = (
        DockerContainer(f"{MIRROR}/axllent/mailpit:latest")
        .with_env("MP_ENABLE_CHAOS", "true")  # tests make its SMTP server refuse (refusing())
        .with_exposed_ports(1025, 8025)
        .waiting_for(LogMessageWaitStrategy("accessible via"))
    )
    with container:
        host = container.get_container_host_ip()
        yield Mailpit(
            host,
            int(container.get_exposed_port(1025)),
            f"http://{host}:{container.get_exposed_port(8025)}",
        )


@pytest.fixture(scope="session")
def core_port() -> int:
    return free_port()


@pytest.fixture(scope="session")
def spare_core_port() -> int:
    """A port for a second Core a test starts on its own infrastructure (MinIO, Redpanda), known
    before Dex starts so Dex accepts that Core's callback too."""
    return free_port()


DEX_PEOPLE = ("newcomer", "existing", "claimed", "product", "forger", "erased")


@pytest.fixture(scope="session")
def dex(core_port: int, spare_core_port: int) -> Iterator[Dex]:
    """Dex on a fixed host port (its issuer URL must be known before it starts), with one
    confidential client for Core and a few people who sign in with passwords."""
    port = free_port()
    issuer = f"http://127.0.0.1:{port}/dex"
    tag = secrets.token_hex(3)
    people = {
        role: IdpPerson(f"{role}.{tag}@idp.resana.test", secrets.token_urlsafe(16), f"{role} {tag}")
        for role in DEX_PEOPLE
    }
    client = Dex(issuer, f"resana-core-{tag}", secrets.token_urlsafe(32), people)
    config = {
        "issuer": issuer,
        "storage": {"type": "memory"},
        "web": {"http": "0.0.0.0:5556"},
        "oauth2": {"skipApprovalScreen": True, "responseTypes": ["code"]},
        "enablePasswordDB": True,
        "staticClients": [
            {
                "id": client.client_id,
                "secret": client.client_secret,
                "name": "Resana",
                "redirectURIs": [
                    f"http://127.0.0.1:{port}/signin/dex/callback"
                    for port in (core_port, spare_core_port)
                ],
            }
        ],
        "staticPasswords": [
            {
                "email": person.email,
                "hash": bcrypt.hashpw(person.password.encode(), bcrypt.gensalt(10)).decode(),
                "username": person.name,
                "userID": f"{role}-{tag}",
            }
            for role, person in people.items()
        ],
    }
    container = (
        DockerContainer(f"{MIRROR}/dexidp/dex:v2.41.1")
        .with_bind_ports(5556, port)
        .with_env("DEX_CONFIG", json.dumps(config))
        .with_kwargs(entrypoint=["sh", "-c"])
        .with_command(['printf "%s" "$DEX_CONFIG" > /tmp/dex.json && exec dex serve /tmp/dex.json'])
        .waiting_for(LogMessageWaitStrategy("listening on"))
    )
    with container:
        yield client


@pytest.fixture(scope="session")
def testprod_port() -> int:
    return free_port()


@pytest.fixture(scope="session")
def manifests(testprod_port: int, tmp_path_factory: Any) -> Path:
    """The six hire products' manifests plus the test product's, as Core loads them at start."""
    directory = tmp_path_factory.mktemp("manifests")
    for path in sorted((ROOT / "deploy" / "products").glob("*.yaml")):
        (directory / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    template = (HERE / "products" / "testprod.yaml").read_text(encoding="utf-8")
    url = f"http://127.0.0.1:{testprod_port}"
    (directory / "testprod.yaml").write_text(
        registry.expand(template, {"TESTPROD_URL": url}), encoding="utf-8"
    )
    return directory


@pytest.fixture(scope="session")
def settings(
    postgres: str,
    valkey: str,
    mailpit: Mailpit,
    dex: Dex,
    core_port: int,
    manifests: Path,
    tmp_path_factory: Any,
) -> Settings:
    base = f"http://127.0.0.1:{core_port}"
    values: dict[str, Any] = {
        "env": "test",
        "issuer": base,
        "public_url": base,
        "database_url": postgres,
        "redis_url": valkey,
        "secret_key": SecretStr(secrets.token_urlsafe(48)),
        "smtp_host": mailpit.smtp_host,
        "smtp_port": mailpit.smtp_port,
        "smtp_starttls": False,
        "mail_from": "Resana <no-reply@resana.test>",
        "storage_path": str(tmp_path_factory.mktemp("files")),
        "log_json": False,
        "log_level": "WARNING",
        "allow_dynamic_registration": True,
        "mcp_allowed_hosts": ["127.0.0.1", "localhost"],
        "sms_provider": "smtp",
        "sms_smtp_domain": "sms.resana.test",
        "sms_webhook_secret": SecretStr(SMS_CALLBACK_SECRET),
        "staff_emails": [STAFF_EMAIL],
        "inbound_domain": "in.resana.test",
        "inbound_smtp_host": "127.0.0.1",
        "inbound_smtp_port": free_port(),
        "quiet_hours": None,
        "webhook_allow_private": True,
        "product_manifests": str(manifests),
        "sandbox_provider": "docker",  # the test engine's own Docker, hardened per sandbox
        "sandbox_image": f"{MIRROR}/library/python:3.13-slim",
        "login_providers": {
            "dex": {
                "label": "Dex",
                "client_id": dex.client_id,
                "client_secret": dex.client_secret,
                "issuer": dex.issuer,
            }
        },
    }
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", postgres)
    command.upgrade(config, "head")
    return Settings(_env_file=None, **values)


@pytest.fixture(scope="session")
def minio() -> Iterator[dict[str, str]]:
    user, password = "resana", secrets.token_urlsafe(18)
    kms = base64.b64encode(secrets.token_bytes(32)).decode()
    container = (
        DockerContainer(f"{MIRROR}/pgsty/minio:RELEASE.2026-08-04T00-00-00Z")
        .with_command(["server", "/data"])
        .with_env("MINIO_ROOT_USER", user)
        .with_env("MINIO_ROOT_PASSWORD", password)
        .with_env("MINIO_KMS_SECRET_KEY", f"resana-key:{kms}")
        .with_exposed_ports(9000)
        .waiting_for(LogMessageWaitStrategy("API:"))
    )
    with container:
        host = container.get_container_host_ip()
        endpoint = f"http://{host}:{container.get_exposed_port(9000)}"
        for _ in range(100):
            try:
                if httpx.get(f"{endpoint}/minio/health/ready", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        yield {"endpoint": endpoint, "access_key": user, "secret_key": password}


@pytest.fixture(scope="session")
def redpanda() -> Iterator[str]:
    port = free_port()
    container = (
        DockerContainer(f"{MIRROR}/redpandadata/redpanda:v26.2.2")
        .with_command(
            [
                "redpanda",
                "start",
                "--mode=dev-container",
                "--smp=1",
                "--overprovisioned",
                "--kafka-addr=internal://0.0.0.0:9092,external://0.0.0.0:19092",
                f"--advertise-kafka-addr=internal://localhost:9092,external://127.0.0.1:{port}",
            ]
        )
        .with_bind_ports(19092, port)
        .waiting_for(LogMessageWaitStrategy("Successfully started Redpanda"))
    )
    with container:
        bootstrap = f"127.0.0.1:{port}"
        asyncio.run(_kafka_ready(bootstrap))
        yield bootstrap


async def _kafka_ready(bootstrap: str) -> None:
    """The startup log line can come before the controller takes topic creation; wait until the
    same topic setup Core runs at startup goes through, so a fresh broker cannot fail its lifespan."""
    deadline = time.monotonic() + 90
    while True:
        try:
            await ensure_topics(bootstrap, (*CORE_EVENT_TOPICS, DEAD_LETTER_TOPIC))
            producer = KafkaPublisher(bootstrap, "readiness")
            await producer.start()
            await producer.stop()
        except KafkaError, OSError:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(0.5)
        else:
            return


def _plain(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(url: str, statement: str) -> None:
    connection = await asyncpg.connect(_plain(url))
    try:
        await connection.execute(statement)
    finally:
        await connection.close()


@pytest.fixture(scope="session")
async def s3_core(
    postgres: str,
    settings: Settings,
    mailpit: Mailpit,
    spare_core_port: int,
    minio: dict[str, str],
    redpanda: str,
) -> AsyncIterator[Core]:
    """A second Core, in a database of its own, that stores files in MinIO and publishes events
    to Redpanda. Dex accepts its callback (spare_core_port)."""
    name = f"s3core_{secrets.token_hex(4)}"
    await _admin(postgres, f'CREATE DATABASE "{name}"')
    url = make_url(postgres).set(database=name).render_as_string(hide_password=False)
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    await asyncio.to_thread(command.upgrade, config, "head")
    base = f"http://127.0.0.1:{spare_core_port}"
    own = settings.model_copy(
        update={
            "issuer": base,
            "public_url": base,
            "database_url": url,
            "storage_backend": "s3",
            "s3_endpoint": minio["endpoint"],
            "s3_bucket": S3_BUCKET,
            "s3_access_key": SecretStr(minio["access_key"]),
            "s3_secret_key": SecretStr(minio["secret_key"]),
            "kafka_bootstrap": redpanda,
            "staff_emails": [f"staff.{name}@resana.test"],
        }
    )
    app = create_app(own)
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=spare_core_port, log_level="warning", lifespan="on"
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        async with httpx.AsyncClient(base_url=base, timeout=120) as http:
            for _ in range(400):
                if server.started:
                    break
                await asyncio.sleep(0.05)
            assert server.started, "the MinIO Core did not start"
            yield Core(base, app.state.rt, http, mailpit)
    finally:
        server.should_exit = True
        await task
        await _admin(postgres, f'DROP DATABASE "{name}" WITH (FORCE)')


LIVE_REQUESTS = pytest.StashKey[int]()


async def _model_requests(rt: Runtime) -> int:
    """HTTP requests this session sent to model providers, read from the real call log."""
    async with rt.sessionmaker() as session:
        rows = (await session.execute(select(AiCall.status, AiCall.cached, AiCall.attempts))).all()
    tried = sum(1 for _, _, attempts in rows for a in attempts if not a.endswith("circuit open"))
    return tried + sum(1 for status, cached, _ in rows if status == "ok" and not cached)


@pytest.fixture(scope="session")
async def core(
    settings: Settings, mailpit: Mailpit, core_port: int, pytestconfig: pytest.Config
) -> AsyncIterator[Core]:
    app = create_app(settings)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=core_port, log_level="warning", lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    base = f"http://127.0.0.1:{core_port}"
    async with httpx.AsyncClient(base_url=base, timeout=120) as http:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started, "Core did not start"
        live: Runtime = app.state.rt
        yield Core(base, live, http, mailpit)
        pytestconfig.stash[LIVE_REQUESTS] = await _model_requests(live)
    server.should_exit = True
    await task


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    if LIVE_REQUESTS in config.stash:
        terminalreporter.write_line(f"live model requests: {config.stash[LIVE_REQUESTS]}")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    here = Path(__file__).parent
    for item in items:
        if here in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.integration)
            if inspect.iscoroutinefunction(getattr(item, "function", None)):
                item.add_marker(pytest.mark.anyio)


@pytest.fixture(scope="session")
async def testprod(core: Core, testprod_port: int) -> AsyncIterator[str]:
    """The test product's MCP server, a separate process on its own port."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(HERE / "products" / "testprod_server.py"),
        "--port",
        str(testprod_port),
        "--core",
        core.base_url,
        "--client-id",
        "testprod-api",
        "--client-secret",
        INTERNAL,
    )
    url = f"http://127.0.0.1:{testprod_port}"
    async with httpx.AsyncClient(base_url=url) as http:
        for _ in range(200):
            with contextlib.suppress(httpx.HTTPError):
                if (await http.get("/healthz")).status_code == 200:
                    break
            await asyncio.sleep(0.05)
        else:
            process.kill()
            raise AssertionError("the test product did not start")
    yield f"{url}/mcp"
    process.terminate()
    await process.wait()


@pytest.fixture(scope="session")
async def staff(core: Core) -> Person:
    """A Resana staff member (``CORE_STAFF_EMAILS``), signed up like anyone else."""
    return await sign_up(core, "Resana Staff", email=STAFF_EMAIL, scope=STAFF_SCOPE)


@pytest.fixture(scope="session")
async def s3_staff(s3_core: Core) -> Person:
    """The S3 Core's staff member, signed up like anyone else."""
    return await sign_up(
        s3_core, "S3 Staff", email=s3_core.rt.settings.staff_emails[0], scope=STAFF_SCOPE
    )


@pytest.fixture(scope="session")
async def stack(core: Core, staff: Person) -> AsyncIterator[platform_stack.Stack]:
    """The Kadr platform tests' world (tests/integration/stack.py) on the session's Core."""
    built = await platform_stack.build(core, staff.browser, staff.user_id, staff.email)
    yield built
    await built.close()


@pytest.fixture(scope="session")
def core_env(settings: Settings) -> dict[str, str]:
    """The test Core's settings as ``CORE_*`` variables, for Core processes the tests start (an
    ``agents`` worker reads the same database, keys and manifests as the API under test)."""
    out: dict[str, str] = {}
    dumped = settings.model_dump(mode="json")
    for name in sorted(settings.model_fields_set):
        value = getattr(settings, name)
        if value is None:
            continue
        if isinstance(value, SecretStr):
            text = value.get_secret_value()
        elif isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, (dict, list)):
            text = json.dumps(dumped[name])
            if "**********" in text:  # a nested secret a worker does not need
                continue
        else:
            text = str(value)
        out[f"CORE_{name.upper()}"] = text
    # sealing (resana_core.crypto) reads the process environment, which tests/conftest.py sets
    out["CORE_SECRET_KEY"] = os.environ["CORE_SECRET_KEY"]
    return out
