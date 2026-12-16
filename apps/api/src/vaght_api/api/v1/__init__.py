"""``/v1``: public pages and tokens, the host's account, calendars, bookings, teams and operations."""

from fastapi import APIRouter

from vaght_api.api.v1 import bookings, calendars, host, me, ops, public, team

router = APIRouter()
router.include_router(public.router)
router.include_router(public.open_router)
router.include_router(me.router)
router.include_router(host.router)
router.include_router(calendars.router)
router.include_router(bookings.router)
router.include_router(team.router)
router.include_router(ops.router)
