"""``GET /v1/me``: who the caller is here, what the plan gives, and what is connected."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from vaght_api.access import Access, access
from vaght_api.deps import PlatformDep, TenantDB
from vaght_api.domain.meetings import LOCATION_KINDS
from vaght_api.errors import problem_responses
from vaght_api.models.hosting import OrgSettings
from vaght_api.services import plans
from vaght_api.services.calendars import provider_enabled, zoom_available
from vaght_api.settings import get_settings

router = APIRouter(tags=["me"])
STD = problem_responses(401, 403)


@router.get(
    "/me",
    responses=STD,
    summary="The calling user in the active organisation",
    description="Check allowed_locations and providers together. A configured Jitsi server exposes its trusted jitsi_base_url. zoom_managed provisions personal meetings through Core. Zoom and Teams also support host-provided HTTPS meeting links.",
)
async def me(
    who: Annotated[Access, Depends(access("vaght.event_types:read"))],
    session: TenantDB,
    platform: PlatformDep,
) -> Any:
    ent = await plans.entitlements(platform, who.tenant_id)
    settings = get_settings()
    org = await session.get(OrgSettings, who.tenant_id)
    return {
        "user_id": who.user_id,
        "org_id": who.tenant_id,
        "orgs": [{"id": o} for o in who.principal.orgs] or [{"id": who.tenant_id}],
        "roles": sorted(who.roles),
        "is_admin": who.is_admin,
        "can_coordinate": who.can_coordinate(),
        "host": None
        if who.host is None
        else {
            "id": who.host.id,
            "username": who.host.username,
            "display_name": who.host.display_name,
            "time_zone": who.host.time_zone,
            "locale": who.host.locale,
            "calendar_system": who.host.calendar_system,
        },
        "plan": ent.plan if ent else None,
        "limits": ent.limits if ent else {},
        "features": ent.features if ent else [],
        "allowed_locations": org.allowed_locations
        if org and org.allowed_locations
        else list(LOCATION_KINDS),
        "providers": {
            **{
                p: provider_enabled(settings, p)
                for p in ("resana", "google", "microsoft", "caldav", "fake")
            },
            "sohbat": settings.sohbat_available,
            "jitsi": bool(settings.jitsi_base_url),
            "jitsi_base_url": settings.jitsi_base_url or None,
            "zoom": True,
            "zoom_managed": await zoom_available(platform, settings, who.host),
            "teams": True,
        },
        "public_url": str(settings.web_url).rstrip("/"),
    }
