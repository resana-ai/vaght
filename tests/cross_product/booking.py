"""Live Core + Vaght + Sohbat smoke. Run only on dedicated test databases."""

import asyncio
import os
import secrets
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryFile
from uuid import uuid4

import asyncpg
import httpx
from harness import Core, authorize, free_port, new_org, sign_up


@asynccontextmanager
async def product(name, core, **extra):
    root = Path(os.environ[f"{name.upper()}_TEST_ROOT"])
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    prefix = name.upper()
    settings = {
        "ENV": "test",
        "DATABASE_URL": os.environ[f"{prefix}_TEST_POSTGRES"],
        "SECRET_KEY": secrets.token_urlsafe(48),
        "OIDC_ISSUER": core.base_url,
        "OIDC_JWKS_URL": f"{core.base_url}/.well-known/jwks.json",
        "PLATFORM_MODE": "http",
        "PLATFORM_API_URL": f"{core.base_url}/platform/v1",
        "PLATFORM_TOKEN_URL": f"{core.base_url}/oauth/token",
        "PLATFORM_CLIENT_SECRET": f"{name}-api-dev-secret",
        "REDIS_URL": os.environ[f"{prefix}_TEST_REDIS"],
        **extra,
    }
    env = {**os.environ, **{f"{prefix}_{k}": v for k, v in settings.items()}}

    async def spawn(*args):
        return await asyncio.create_subprocess_exec(
            str(root / ".venv/bin/python"), "-m", *args, cwd=root, env=env, stdout=logs, stderr=logs
        )

    with TemporaryFile(mode="w+") as logs:
        migration = await spawn(f"{name}_api.migrate", "upgrade", "head")
        assert await migration.wait() == 0, f"{name} migration"
        server = await spawn(
            "uvicorn",
            f"{name}_api.main:create_app",
            "--factory",
            "--port",
            str(port),
            "--no-access-log",
        )
        try:
            async with httpx.AsyncClient(base_url=base, timeout=20) as client:
                for _ in range(150):
                    if server.returncode is not None:
                        raise RuntimeError(f"{name} stopped")
                    try:
                        await client.get("/healthz")
                        break
                    except httpx.ConnectError:
                        await asyncio.sleep(0.1)

                @asynccontextmanager
                async def worker():
                    env["VAGHT_SYNC_PORT"] = str(free_port())
                    sync = await spawn("vaght_sync")
                    try:
                        yield
                    finally:
                        if sync.returncode is None:
                            sync.terminate()
                            await sync.wait()

                yield client, worker
        finally:
            if server.returncode is None:
                server.terminate()
                await server.wait()


def success(resp, code=200):

    assert resp.status_code == code, (
        resp.request.method,
        resp.status_code,
        resp.headers.get("content-type"),
    )
    return resp.json()


async def test_shared_smoke(core: Core):
    assert core.rt.settings.env == "test"
    for product_name in ("VAGHT", "SOHBAT"):
        assert "test" in os.environ[f"{product_name}_TEST_POSTGRES"].rsplit("/", 1)[-1]
    suffix = secrets.token_hex(4)
    owner = await sign_up(core, "Ada Demo")
    try:
        org = await new_org(core, owner, "Interview " + suffix)
        print("Core signup + organization and installation OK")

        async def auth(name, scopes):
            token = await authorize(
                core, owner.browser, name + "-web", "openid profile email " + scopes
            )
            return {"Authorization": "Bearer " + token, "X-Resana-Org": org}

        sh = await auth("sohbat", "sohbat.kits:write sohbat.live:write")
        vh = await auth(
            "vaght",
            "vaght.event_types:write vaght.event_types:read vaght.schedules:write vaght.schedules:read vaght.bookings:read vaght.bookings:write",
        )
        print("Sohbat and Vaght authorization code PKCE OK")
        async with AsyncExitStack() as stack:
            s, _ = await stack.enter_async_context(product("sohbat", core, VAGHT_ENABLED="true"))
            v, worker = await stack.enter_async_context(
                product("vaght", core, SOHBAT_ENABLED="true", SOHBAT_URL=str(s.base_url))
            )

            async def post(client, path, data, headers=None, code=201):
                return success(
                    await client.post(
                        "/v1/" + path,
                        json=data,
                        headers={**(headers or {}), "Idempotency-Key": str(uuid4())},
                    ),
                    code,
                )

            kit = await post(
                s,
                "kits",
                {"title": "Support", "template_id": "customer_support", "language": "en"},
                sh,
            )
            await post(
                v,
                "host",
                dict(username="host" + suffix, display_name="Ada Demo", time_zone="Asia/Tehran"),
                vh,
            )
            event = await post(
                v,
                "event-types",
                dict(
                    slug="interview",
                    title="Support Interview",
                    durations=[60],
                    locations=[{"kind": "sohbat", "label": "Sohbat"}],
                    min_notice_min=60,
                    buffer_after=0,
                ),
                vh,
            )
            today = datetime.now(UTC).date()
            dates = {
                "from": (today + timedelta(days=2)).isoformat(),
                "to": (today + timedelta(days=8)).isoformat(),
                "tz": "Asia/Tehran",
            }
            days = success(
                await v.get(f"/v1/public/event-types/{event['id']}/slots", params=dates)
            )["days"]
            slots = [slot["start"] for day in days for slot in day["slots"]]
            assert len(slots) >= 12
            guest = dict(
                name="سامان احمدی", phone="09351112233", time_zone="Asia/Tehran", locale="fa"
            )
            waiting = await post(
                v,
                "public/bookings",
                {"event_type_id": event["id"], "start": slots[-1], "guest": guest},
            )
            assert waiting["status"] == "confirmed"
            assert not waiting["location"].get("url")
            manage = "/v1/public/bookings/" + waiting["manage_url"].rsplit("/", 1)[-1]
            await post(s, f"kits/{kit['id']}/publish", {}, sh, 200)
            async with worker():
                for _attempt in range(25):
                    await asyncio.sleep(0.5)
                    ready = success(await v.get(manage))["location"].get("url")
                    if ready:
                        break
                assert ready
                assert "/live/" in ready
            print("Deferred reservation recovered after kit publication")
            waiting_room = ready.rsplit("/", 1)[-1]
            wait_view = success(await s.get("/v1/live-rooms/" + waiting_room))
            assert wait_view["consent"] == "pending"
            await post(
                v, manage.removeprefix("/v1/") + "/cancel", {"reason_code": "other"}, code=200
            )
            assert (await s.get("/v1/live-rooms/" + waiting_room)).status_code == 404
            booked = await post(
                v,
                "public/bookings",
                {"event_type_id": event["id"], "start": slots[0], "guest": guest},
            )
            assert booked["status"] == "confirmed"
            assert "/live/" in booked["location"].get("url", ""), booked["location"]
            room_id = booked["location"]["url"].rsplit("/", 1)[-1]
            print("Room in booking response OK")
            token = booked["manage_url"].rsplit("/", 1)[-1]
            dsn = os.environ["SOHBAT_TEST_POSTGRES"].replace("postgresql+asyncpg:", "postgresql:")
            db = await asyncpg.connect(dsn)
            stack.push_async_callback(db.close)

            async def check_room(booking, status):
                room = await db.fetchrow(
                    "SELECT tenant_id, external_ref, interviewer_id, scheduled_at, status FROM live_sessions WHERE id=$1",
                    room_id,
                )
                assert room["tenant_id"] == org
                assert room["interviewer_id"] == owner.user_id
                assert room["external_ref"] == "vaght:" + booking["id"]
                assert room["scheduled_at"] == datetime.fromisoformat(booking["start"])
                assert room["status"] == status
                print("Sohbat database confirms", status)

            await check_room(booked, "scheduled")
            conflict = await post(
                v, f"public/bookings/{token}/reschedule", {"start": slots[1]}, code=409
            )
            assert conflict["code"] == "slot_unavailable"
            moved = await post(
                v, f"public/bookings/{token}/reschedule", {"start": slots[8]}, code=200
            )
            assert moved["location"]["url"] == booked["location"]["url"]
            await check_room(moved, "scheduled")
            candidate = f"live-rooms/{room_id}"
            view = success(await s.get("/v1/" + candidate))
            assert view["consent"] == "pending"
            assert view["title"] == "Support Interview"
            consent = await post(s, candidate + "/consent", {"granted": True}, code=200)
            assert consent["status"] == "granted"
            assert success(await s.get("/v1/" + candidate))["consent"] == "granted"
            print("Candidate notice and consent saved")
            cancelled = await post(
                v, f"public/bookings/{token}/cancel", {"reason_code": "illness"}, code=200
            )
            assert cancelled["status"] == "cancelled"
            await check_room(moved, "cancelled")
            assert (await s.get("/v1/" + candidate)).status_code == 404
            assert (
                await s.post("/v1/" + candidate + "/consent", json={"granted": True})
            ).status_code == 404
    finally:
        await owner.browser.aclose()
