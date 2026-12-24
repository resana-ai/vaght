from datetime import UTC, datetime

import structlog
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from resana_core.kit.events import CloudEvent
from resana_core.models import ProcessedEvent
from resana_core.runtime import Runtime
from resana_core.services import marketplace, webhooks

log = structlog.get_logger(__name__)

CONSUMER = "core-products"


async def handle(rt: Runtime, topic: str, event: CloudEvent) -> None:
    async with rt.sessionmaker() as session, session.begin():
        fresh = await session.execute(
            insert(ProcessedEvent)
            .values(consumer=CONSUMER, event_id=event.id, processed_at=datetime.now(UTC))
            .on_conflict_do_nothing()
            .returning(ProcessedEvent.event_id)
        )
        if fresh.first() is None:
            return
        routed = await webhooks.route(session, event)
        product = event.type.split(".", 1)[0]
        if event.type == f"{product}.application.stage_changed":
            resana_id = event.data.get("resana_application_id")
            status = event.data.get("core_status")
            if resana_id and status:
                await marketplace.sync_status(
                    session,
                    product=product,
                    application_id=str(resana_id),
                    product_status=str(status),
                    product_ref=str(event.data.get("application_id") or "") or None,
                )
        if routed:
            await session.execute(
                text("SELECT pg_notify('platform_webhooks', :id)"), {"id": event.id}
            )
    log.debug("core.event_handled", topic=topic, type=event.type, webhooks=routed)
