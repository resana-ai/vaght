"""Files whose retention has ended are deleted for good by the scheduler's ``retention`` job, on a
Core that stores files in MinIO. A data export (kept 30 days) loses its blob and then its row, the
request no longer links to it, and the audit log holds counts only. A file with no retention end
stays, and a second run does nothing."""

import secrets
from datetime import UTC, datetime, timedelta

from harness import Core, answer_dsr, blob_exists, sign_up
from sqlalchemy import func, select

from resana_core.models import AuditEvent, DsrRequest, StoredFile
from resana_core.services import files

V1 = "/platform/v1"


async def test_an_export_is_deleted_from_storage_when_its_retention_ends(
    s3_core: Core, minio: dict[str, str]
) -> None:
    core = s3_core
    person = await sign_up(core, "Retention Person")

    kept = await core.http.post(
        f"{V1}/files",
        files={"file": ("notes.txt", b"my own notes " * 40, "text/plain")},
        data={"purpose": "notes"},
        headers=person.auth(),
    )
    assert kept.status_code == 201, kept.text

    asked = await core.http.post(
        f"{V1}/me/dsr",
        json={"kind": "access"},
        headers={**person.auth(), "Idempotency-Key": secrets.token_hex(8)},
    )
    assert asked.status_code == 202, asked.text
    dsr_id = asked.json()["dsr_id"]
    async with core.rt.sessionmaker() as session:
        expected = await session.scalar(
            select(DsrRequest.expected_products).where(DsrRequest.id == dsr_id)
        )
    assert expected is not None
    await answer_dsr(core, dsr_id, list(expected))

    listed = (await core.http.get(f"{V1}/me/dsr", headers=person.auth())).json()["items"]
    view = next(item for item in listed if item["id"] == dsr_id)
    assert view["status"] == "completed"
    assert view["export_url"]
    downloaded = await core.http.get(view["export_url"])
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.json()["request_id"] == dsr_id

    async with core.rt.sessionmaker() as session:
        export_id = await session.scalar(
            select(DsrRequest.export_file_id).where(DsrRequest.id == dsr_id)
        )
        assert export_id
        export = await session.get(StoredFile, export_id)
        own = await session.get(StoredFile, kept.json()["file_id"])
    assert export is not None
    assert own is not None
    assert export.retain_until is not None
    assert own.retain_until is None
    assert blob_exists(minio, export.storage_key)
    assert blob_exists(minio, own.storage_key)

    # before the retention ends the job leaves the export alone
    assert await files.purge_expired(core.rt, now=export.retain_until - timedelta(minutes=1)) == 0
    assert blob_exists(minio, export.storage_key)

    moment = export.retain_until + timedelta(minutes=1)
    started = datetime.now(UTC).replace(microsecond=0)  # audit times are whole seconds
    purged = await files.purge_expired(core.rt, now=moment)
    assert purged >= 1
    assert not blob_exists(minio, export.storage_key)
    async with core.rt.sessionmaker() as session:
        assert await session.get(StoredFile, export.id) is None
        assert (
            await session.scalar(select(DsrRequest.export_file_id).where(DsrRequest.id == dsr_id))
            is None
        )
        assert await session.get(StoredFile, own.id) is not None
        left = await session.scalar(
            select(func.count()).select_from(StoredFile).where(StoredFile.retain_until <= moment)
        )
        assert left == 0
        entries = (
            await session.scalars(
                select(AuditEvent).where(
                    AuditEvent.action == "files.purged", AuditEvent.at >= started
                )
            )
        ).all()
    assert entries
    for entry in entries:
        assert set(entry.meta) == {"files", "bytes"}
        assert entry.subject is None
    assert sum(e.meta["files"] for e in entries) == purged
    assert blob_exists(minio, own.storage_key)

    # the export link is gone from the request; the file the person keeps still downloads
    listed = (await core.http.get(f"{V1}/me/dsr", headers=person.auth())).json()["items"]
    assert next(item for item in listed if item["id"] == dsr_id)["export_url"] is None
    assert (await core.http.get(view["export_url"])).status_code == 404
    content = await core.http.get(f"{V1}/files/{own.id}/content", headers=person.auth())
    assert content.status_code == 200, content.text

    # a second run finds nothing
    assert await files.purge_expired(core.rt, now=moment) == 0
