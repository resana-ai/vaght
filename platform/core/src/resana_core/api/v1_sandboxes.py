"""Sandboxes: isolated machines that run code for an organization, with no network by default.

Products call these with service tokens (Kadr grades take-home code, analytics run in them) and
people with their own tokens. A sandbox is seen by whoever created it, by its product's service
and by the organization's owners and admins. ``POST /sandboxes/run`` is the one-shot form:
files in, one command, outputs back, sandbox gone.

``egress`` lets a sandbox reach the hosts it names (within ``CORE_SANDBOX_EGRESS_ALLOW``, on the
opensandbox provider). An agent's token may not ask for it here: an agent asks through the MCP
tool ``core.run_code``, where network access makes the call outward and a person approves it.
"""

import base64
import binascii
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core.deps import Authed, Caller, Db, OrgHint, Rt, org_scope
from resana_core.errors import forbidden, invalid, not_found
from resana_core.models import Membership, Sandbox
from resana_core.sandbox import service
from resana_core.sandbox.service import FileIn, Owner

router = APIRouter(prefix="/platform/v1", tags=["sandboxes"])

MANAGERS = ("owner", "admin")


class LimitsIn(BaseModel):
    cpus: float | None = Field(default=None, gt=0)
    memory_mb: int | None = Field(default=None, gt=0)
    pids: int | None = Field(default=None, gt=0)
    disk_mb: int | None = Field(default=None, gt=0)


class SandboxIn(BaseModel):
    org_id: str | None = None
    image: str | None = None
    ttl_seconds: int | None = None
    env: dict[str, str] = Field(default_factory=dict)
    limits: LimitsIn | None = None
    egress: list[str] = Field(default_factory=list, max_length=20)


class ExecIn(BaseModel):
    command: str | list[str]
    timeout_seconds: int | None = Field(default=None, gt=0)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None


class FileBody(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    content: str
    encoding: Literal["utf-8", "base64"] = "utf-8"

    def file(self) -> FileIn:
        if self.encoding == "base64":
            try:
                return FileIn(self.path, base64.b64decode(self.content, validate=True))
            except (binascii.Error, ValueError) as exc:
                raise invalid("content is not valid base64", field="content") from exc
        return FileIn(self.path, self.content.encode())


class FilesIn(BaseModel):
    path: str | None = Field(default=None, max_length=500)
    content: str | None = None
    encoding: Literal["utf-8", "base64"] = "utf-8"
    files: list[FileBody] = Field(default_factory=list, max_length=50)

    def all(self) -> list[FileIn]:
        items = list(self.files)
        if self.path is not None:
            items.append(
                FileBody(path=self.path, content=self.content or "", encoding=self.encoding)
            )
        if not items:
            raise invalid("send a path and content, or files")
        return [item.file() for item in items]


class RunIn(BaseModel):
    org_id: str | None = None
    command: str | list[str] | None = None
    code: str | None = Field(default=None, max_length=200_000)
    language: Literal["python", "shell"] = "python"
    files: list[FileBody] = Field(default_factory=list, max_length=50)
    outputs: list[str] = Field(default_factory=list, max_length=20)
    timeout_seconds: int | None = Field(default=None, gt=0)
    env: dict[str, str] = Field(default_factory=dict)
    image: str | None = None
    egress: list[str] = Field(default_factory=list, max_length=20)


def _egress(who: Caller, hosts: list[str]) -> list[str]:
    if hosts and who.kind == "agent":
        raise forbidden(
            "an agent asks for network access through the MCP tool core.run_code, "
            "where a person approves it"
        )
    return hosts


def owner_of(who: Caller, org_id: str, run_id: str | None = None) -> Owner:
    product = who.product_or_core
    created_by = f"service:{product}" if who.kind == "service" else f"user:{who.sub}"
    return Owner(
        org_id=org_id, product=product, created_by=created_by, actor=who.actor, run_id=run_id
    )


async def _org(session: AsyncSession, who: Caller, hint: str | None, body: str | None) -> str:
    org_id = await org_scope(session, who, hint or body)
    await session.commit()  # no connection idles on the request while a sandbox works
    return org_id


async def _manager(session: AsyncSession, who: Caller, org_id: str) -> bool:
    if who.user is None:
        return False
    role = await session.scalar(
        select(Membership.role).where(
            Membership.org_id == org_id, Membership.user_id == who.user.id
        )
    )
    return role in MANAGERS


async def _visible(
    session: AsyncSession, rt: Rt, who: Caller, org_id: str, sandbox_id: str
) -> Sandbox:
    row = await rt.ai.sandboxes.get(session, sandbox_id, org_id)
    mine = row.created_by == owner_of(who, org_id).created_by
    product_service = who.kind == "service" and who.product == row.product
    if not (mine or product_service or await _manager(session, who, org_id)):
        raise not_found("sandbox")
    await session.commit()
    return row


@router.post("/sandboxes", status_code=201)
async def create_sandbox(
    body: SandboxIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    egress = _egress(who, body.egress)
    org_id = await _org(session, who, org, body.org_id)
    row = await rt.ai.sandboxes.create(
        owner_of(who, org_id),
        image=body.image,
        ttl_seconds=body.ttl_seconds,
        env=body.env,
        limits=body.limits.model_dump(exclude_none=True) if body.limits else None,
        egress=egress,
    )
    return service.view(row)


@router.get("/sandboxes")
async def list_sandboxes(
    who: Authed,
    session: Db,
    rt: Rt,
    org: OrgHint,
    status: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    query = select(Sandbox).where(Sandbox.org_id == org_id)
    if status == "live":
        query = query.where(Sandbox.status.in_(service.LIVE))
    elif status:
        query = query.where(Sandbox.status == status)
    owner = owner_of(who, org_id)
    if not await _manager(session, who, org_id):
        query = query.where(
            Sandbox.product == owner.product
            if who.kind == "service"
            else Sandbox.created_by == owner.created_by
        )
    rows = (await session.scalars(query.order_by(Sandbox.created_at.desc()).limit(limit))).all()
    return {
        "items": [service.view(r) for r in rows],
        "quota": await rt.ai.sandboxes.quota(session, org_id, owner.product),
        "provider": rt.settings.sandbox_provider,
    }


@router.get("/sandboxes/{sandbox_id}")
async def get_sandbox(
    sandbox_id: str, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    return service.view(await _visible(session, rt, who, org_id, sandbox_id))


@router.post("/sandboxes/run")
async def run_once(body: RunIn, who: Authed, session: Db, rt: Rt, org: OrgHint) -> dict[str, Any]:
    egress = _egress(who, body.egress)
    org_id = await _org(session, who, org, body.org_id)
    owner = owner_of(who, org_id)
    files = [f.file() for f in body.files]
    if body.code is not None:
        if body.command is not None:
            raise invalid("send code or a command, not both")
        return await rt.ai.sandboxes.run_code(
            owner,
            language=body.language,
            code=body.code,
            files=files,
            outputs=body.outputs,
            seconds=body.timeout_seconds,
            egress=egress,
        )
    if body.command is None:
        raise invalid("send code or a command")
    return await rt.ai.sandboxes.run(
        owner,
        argv=service.command_argv(body.command),
        files=files,
        outputs=body.outputs,
        seconds=body.timeout_seconds,
        env=body.env,
        image=body.image,
        egress=egress,
    )


@router.post("/sandboxes/{sandbox_id}/exec")
async def exec_command(
    sandbox_id: str, body: ExecIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    await _visible(session, rt, who, org_id, sandbox_id)
    result = await rt.ai.sandboxes.exec(
        sandbox_id,
        org_id,
        service.command_argv(body.command),
        actor=who.actor,
        seconds=body.timeout_seconds,
        env=body.env,
        cwd=body.cwd,
    )
    return result.public()


@router.put("/sandboxes/{sandbox_id}/files")
async def put_files(
    sandbox_id: str, body: FilesIn, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    await _visible(session, rt, who, org_id, sandbox_id)
    written = await rt.ai.sandboxes.write(sandbox_id, org_id, body.all(), actor=who.actor)
    return {"files": written}


@router.get("/sandboxes/{sandbox_id}/files")
async def get_file(
    sandbox_id: str,
    who: Authed,
    session: Db,
    rt: Rt,
    org: OrgHint,
    path: Annotated[str, Query(min_length=1, max_length=500)],
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    await _visible(session, rt, who, org_id, sandbox_id)
    full, data = await rt.ai.sandboxes.read(sandbox_id, org_id, path)
    return service.file_view(full, data)


@router.delete("/sandboxes/{sandbox_id}")
async def stop_sandbox(
    sandbox_id: str, who: Authed, session: Db, rt: Rt, org: OrgHint
) -> dict[str, Any]:
    org_id = await org_scope(session, who, org)
    await _visible(session, rt, who, org_id, sandbox_id)
    return service.view(await rt.ai.sandboxes.stop(sandbox_id, org_id, actor=who.actor))
