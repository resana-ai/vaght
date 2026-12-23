import argparse
import asyncio
import sys
from datetime import timedelta
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from resana_core.kit.telemetry import setup_logging
from resana_core.models import User
from resana_core.runtime import Runtime
from resana_core.services import marketplace
from resana_core.settings import get_settings
from resana_core.workers import runner, scheduler

APP_ROOT = Path(__file__).resolve().parent.parent.parent


def migrate() -> None:
    settings = get_settings()
    root = Path(settings.migrations_root) if settings.migrations_root else APP_ROOT
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", settings.database_direct_url or settings.database_url)
    command.upgrade(config, "head")


async def make_staff(email: str) -> int:
    rt = Runtime.build(get_settings())
    try:
        async with rt.sessionmaker() as session, session.begin():
            user = await session.scalar(select(User).where(func.lower(User.email) == email.lower()))
            if user is None:
                print(f"no account uses {email}; sign up first", file=sys.stderr)
                return 1
            user.is_staff = True
        print(f"{email} is now platform staff")
        return 0
    finally:
        await rt.stop()


async def rotate_keys(grace_minutes: int) -> int:
    rt = Runtime.build(get_settings())
    try:
        kid = await rt.keys.rotate(grace=timedelta(minutes=grace_minutes))
        print(f"new signing key {kid} is active")
        return 0
    finally:
        await rt.stop()


BACKFILLS = ("closed-org-jobs", "uninstalled-product-jobs")


async def backfill(task: str) -> int:
    """One-off data fixes; each is idempotent, so running one again changes nothing."""
    rt = Runtime.build(get_settings())
    try:
        if task == "closed-org-jobs":
            closed = await marketplace.backfill_closed_org_jobs(rt.sessionmaker)
            print(f"closed {closed} job(s) of closed organizations")
        elif task == "uninstalled-product-jobs":
            closed = await marketplace.backfill_uninstalled_product_jobs(rt.sessionmaker)
            print(f"closed {closed} job(s) of products uninstalled from their organization")
        return 0
    finally:
        await rt.stop()


async def work(port: int, inbound_smtp: bool) -> None:
    await runner.run(Runtime.build(get_settings()), port=port, inbound_smtp=inbound_smtp)


async def schedule(port: int) -> None:
    await scheduler.run(Runtime.build(get_settings()), port=port)


async def agents(port: int, concurrency: int | None) -> None:
    from resana_core.agents import worker as agent_worker

    settings = get_settings()
    setup_logging("resana-core-agents", settings.log_level, json=settings.log_json)
    await agent_worker.run(Runtime.build(settings), port=port, concurrency=concurrency)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="resana-core")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8080)
    serve.add_argument("--workers", type=int, default=1)
    worker = sub.add_parser("worker")
    worker.add_argument("--port", type=int, default=8019)
    worker.add_argument("--no-inbound-smtp", action="store_true")
    timer = sub.add_parser("scheduler")
    timer.add_argument("--port", type=int, default=8020)
    agent_role = sub.add_parser("agents")
    agent_role.add_argument("--port", type=int, default=8029)
    agent_role.add_argument("--concurrency", type=int, default=None)
    sub.add_parser("migrate")
    staff = sub.add_parser("make-staff")
    staff.add_argument("email")
    rotate = sub.add_parser("rotate-keys")
    rotate.add_argument("--grace-minutes", type=int, default=60)
    fix = sub.add_parser("backfill", help="run a one-off, idempotent data fix")
    fix.add_argument("task", choices=BACKFILLS)
    args = parser.parse_args(argv)
    if args.command == "serve":
        uvicorn.run(
            "resana_core.main:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            workers=args.workers,
            proxy_headers=True,
            forwarded_allow_ips="*",
            log_level="info",
        )
        return 0
    if args.command == "worker":
        asyncio.run(work(args.port, not args.no_inbound_smtp))
        return 0
    if args.command == "scheduler":
        asyncio.run(schedule(args.port))
        return 0
    if args.command == "agents":
        asyncio.run(agents(args.port, args.concurrency))
        return 0
    if args.command == "migrate":
        migrate()
        return 0
    if args.command == "make-staff":
        return asyncio.run(make_staff(args.email))
    if args.command == "rotate-keys":
        return asyncio.run(rotate_keys(args.grace_minutes))
    if args.command == "backfill":
        return asyncio.run(backfill(args.task))
    return 2
