from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from sqlalchemy import select

from resana_core.errors import ProblemError
from resana_core.models import (
    BrowserSession,
    DsrRequest,
    MarketApplication,
    MarketJob,
    NotificationPreference,
    OAuthClient,
    OAuthConsent,
    Org,
    StoredFile,
)
from resana_core.services import (
    accounts,
    calendar,
    consent,
    federation,
    files,
    marketplace,
    oauth,
    orgs,
)
from resana_core.services.comms import DEFAULT_EMAIL_KINDS
from resana_core.web.core import Visit, Visitor, check_csrf, redirect, render

router = APIRouter(include_in_schema=False)
Text = Annotated[str, Form()]
OptText = Annotated[str, Form()]

EMAIL_KINDS = (
    "mention",
    "approval_requested",
    "offer_decision",
    "interview_assigned",
    "application_received",
    "digest",
)
WEEKDAY_ORDER = ("sat", "sun", "mon", "tue", "wed", "thu", "fri")


def _gate(v: Visitor) -> Response | None:
    if v.user is None:
        query = v.request.url.path + (f"?{v.request.url.query}" if v.request.url.query else "")
        return redirect(v, f"/signin?{urlencode({'next': query})}")
    return None


def _error_text(v: Visitor, exc: ProblemError) -> str:
    key = f"errors.{exc.code}"
    reason = exc.extra.get("reason")
    if reason and v.t.has(f"auth.password_{reason}"):
        return v.t(f"auth.password_{reason}")
    return v.t(key) if v.t.has(key) else exc.detail


@router.get("/account", response_model=None)
async def profile(v: Visit, saved: str = "", reset: str = "", closed: str = "") -> Response:
    if gate := _gate(v):
        return gate
    memberships = await orgs.my_orgs(v.session, v.me.id)
    notice = None
    if saved:
        notice = v.t("account.saved")
    elif reset:
        notice = v.t("account.password_reset_done")
    elif closed:
        notice = v.t("org.closed_notice")
    return render(
        v,
        "account/profile.html",
        section="profile",
        memberships=memberships,
        notice=notice,
    )


@router.post("/account", response_model=None)
async def save_profile(
    v: Visit,
    name: Text,
    csrf: Text,
    locale: OptText = "en",
    timezone: OptText = "Asia/Tehran",
    phone: OptText = "",
) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    try:
        await accounts.update_profile(
            v.session, v.me, name=name, locale=locale, timezone=timezone, phone=phone
        )
    except ProblemError as exc:
        memberships = await orgs.my_orgs(v.session, v.me.id)
        return render(
            v,
            "account/profile.html",
            status=exc.status,
            section="profile",
            memberships=memberships,
            error=_error_text(v, exc),
        )
    response = redirect(v, f"/account?saved=1&lang={v.me.locale}")
    return response


async def _security_page(
    v: Visitor, *, notice: str | None = None, error: str | None = None, status: int = 200
) -> Response:
    now = datetime.now(UTC)
    sessions = (
        await v.session.scalars(
            select(BrowserSession)
            .where(
                BrowserSession.user_id == v.me.id,
                BrowserSession.revoked_at.is_(None),
                BrowserSession.expires_at > now,
            )
            .order_by(BrowserSession.last_seen_at.desc())
        )
    ).all()
    return render(
        v,
        "account/security.html",
        status=status,
        section="security",
        sessions=sessions,
        current=v.current.id if v.browser else None,
        phone_pending=(v.me.profile or {}).get("pending_phone"),
        linked=await federation.linked(v.session, v.me.id),
        providers={key: p.label for key, p in federation.enabled(v.rt.settings).items()},
        notice=notice,
        error=error,
    )


@router.get("/account/security", response_model=None)
async def security(v: Visit, done: str = "", phone: str = "") -> Response:
    if gate := _gate(v):
        return gate
    notice = None
    if done:
        notice = v.t("account.password_changed")
    elif phone:
        notice = v.t("account.phone_saved")
    return await _security_page(v, notice=notice)


@router.post("/account/phone", response_model=None)
async def add_phone(v: Visit, phone: Text, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    try:
        await accounts.phone_start(v.session, v.rt, v.me, phone=phone, locale=v.t.locale)
    except ProblemError as exc:
        await v.rollback()
        return await _security_page(v, error=_error_text(v, exc), status=exc.status)
    return redirect(v, "/account/security")


@router.post("/account/phone/verify", response_model=None)
async def verify_phone(v: Visit, code: Text, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    try:
        await accounts.phone_finish(v.session, v.me, code=code)
    except ProblemError as exc:
        if exc.code == "code_invalid":
            await v.session.commit()
        else:
            await v.rollback()
        return await _security_page(v, error=_error_text(v, exc), status=exc.status)
    return redirect(v, "/account/security?phone=1")


@router.post("/account/password", response_model=None)
async def password(
    v: Visit, new_password: Text, csrf: Text, current_password: OptText = ""
) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    try:
        await accounts.change_password(
            v.session, v.me, current=current_password, new=new_password, keep_session=v.current.id
        )
    except ProblemError as exc:
        await v.rollback()
        return await _security_page(v, error=_error_text(v, exc), status=exc.status)
    return redirect(v, "/account/security?done=1")


@router.post("/account/linked/{identity_id}/unlink", response_model=None)
async def unlink(identity_id: str, v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    await federation.unlink(v.session, v.me, identity_id)
    return redirect(v, "/account/security")


@router.post("/account/sessions/{session_id}/revoke", response_model=None)
async def revoke_session(session_id: str, v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    await accounts.revoke_session(v.session, session_id, user_id=v.me.id)
    return redirect(v, "/account/security")


@router.post("/account/sessions/revoke-others", response_model=None)
async def revoke_others(v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    await accounts.revoke_all_sessions(v.session, v.me.id, except_id=v.current.id)
    return redirect(v, "/account/security")


@router.get("/account/notifications", response_model=None)
async def notifications(v: Visit, saved: str = "") -> Response:
    if gate := _gate(v):
        return gate
    pref = await v.session.get(NotificationPreference, v.me.id)
    enabled = set(pref.email_kinds) if pref else set(DEFAULT_EMAIL_KINDS)
    return render(
        v,
        "account/notifications.html",
        section="notifications",
        kinds=EMAIL_KINDS,
        enabled=enabled,
        notice=v.t("account.saved") if saved else None,
    )


@router.post("/account/notifications", response_model=None)
async def save_notifications(v: Visit) -> Response:
    form = await v.request.form()
    check_csrf(v, str(form.get("csrf") or ""))
    if gate := _gate(v):
        return gate
    kinds = [k for k in EMAIL_KINDS if form.get(f"kind_{k}") == "on"]
    pref = await v.session.get(NotificationPreference, v.me.id)
    now = datetime.now(UTC)
    if pref is None:
        v.session.add(
            NotificationPreference(
                user_id=v.me.id, email_kinds=kinds, quiet_hours={}, digest="off", updated_at=now
            )
        )
    else:
        pref.email_kinds = kinds
        pref.updated_at = now
    return redirect(v, "/account/notifications?saved=1")


@router.get("/account/calendar", response_model=None)
async def calendar_page(v: Visit, feed: str = "", saved: str = "") -> Response:
    if gate := _gate(v):
        return gate
    row = await calendar.availability_of(v.session, v.me)
    feed_url = f"{v.rt.settings.public_url.rstrip('/')}/calendar/feeds/{feed}.ics" if feed else None
    return render(
        v,
        "account/calendar.html",
        section="calendar",
        availability=row,
        weekdays=WEEKDAY_ORDER,
        feed_url=feed_url,
        has_feed=row.feed_token_hash is not None,
        notice=v.t("account.saved") if saved else None,
    )


@router.post("/account/calendar", response_model=None)
async def save_calendar(v: Visit) -> Response:
    form = await v.request.form()
    check_csrf(v, str(form.get("csrf") or ""))
    if gate := _gate(v):
        return gate
    weekly: dict[str, list[list[str]]] = {}
    for day in WEEKDAY_ORDER:
        if form.get(f"{day}_on") == "on":
            weekly[day] = [
                [str(form.get(f"{day}_from") or "09:00"), str(form.get(f"{day}_to") or "17:00")]
            ]
        else:
            weekly[day] = []
    row = await calendar.availability_of(v.session, v.me)
    try:
        await calendar.set_availability(
            v.session,
            v.me,
            weekly=weekly,
            time_off=row.time_off,
            timezone=str(form.get("timezone") or v.me.timezone),
        )
    except ProblemError as exc:
        return render(
            v,
            "account/calendar.html",
            status=exc.status,
            section="calendar",
            availability=row,
            weekdays=WEEKDAY_ORDER,
            feed_url=None,
            has_feed=row.feed_token_hash is not None,
            error=_error_text(v, exc),
        )
    return redirect(v, "/account/calendar?saved=1")


@router.post("/account/calendar/time-off", response_model=None)
async def add_time_off(
    v: Visit, start: Text, end: Text, csrf: Text, note: OptText = ""
) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    row = await calendar.availability_of(v.session, v.me)
    tz = v.me.timezone
    try:
        await calendar.set_availability(
            v.session,
            v.me,
            weekly=row.weekly,
            timezone=row.timezone,
            time_off=[
                *row.time_off,
                {
                    "start": f"{start}:00{_offset(tz)}",
                    "end": f"{end}:00{_offset(tz)}",
                    "note": note,
                },
            ],
        )
    except ProblemError as exc:
        return render(
            v,
            "account/calendar.html",
            status=exc.status,
            section="calendar",
            availability=row,
            weekdays=WEEKDAY_ORDER,
            feed_url=None,
            has_feed=row.feed_token_hash is not None,
            error=_error_text(v, exc),
        )
    return redirect(v, "/account/calendar?saved=1")


def _offset(tz: str) -> str:
    offset = datetime.now(ZoneInfo(tz)).strftime("%z")
    return f"{offset[:3]}:{offset[3:]}"


@router.post("/account/calendar/time-off/{index}/delete", response_model=None)
async def delete_time_off(index: int, v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    row = await calendar.availability_of(v.session, v.me)
    row.time_off = [b for i, b in enumerate(row.time_off) if i != index]
    return redirect(v, "/account/calendar")


@router.post("/account/calendar/feed", response_model=None)
async def rotate_feed(v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    token = await calendar.rotate_feed(v.session, v.me)
    return redirect(v, f"/account/calendar?feed={token}")


@router.get("/account/apps", response_model=None)
async def apps(v: Visit) -> Response:
    if gate := _gate(v):
        return gate
    rows = (
        await v.session.execute(
            select(OAuthConsent, OAuthClient)
            .join(OAuthClient, OAuthClient.id == OAuthConsent.client_id)
            .where(OAuthConsent.user_id == v.me.id)
            .order_by(OAuthConsent.granted_at.desc())
        )
    ).all()
    catalog = await oauth.known_scopes(v.session)
    return render(v, "account/apps.html", section="apps", grants=rows, catalog=catalog)


@router.post("/account/apps/{client_id}/revoke", response_model=None)
async def revoke_app(client_id: str, v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    await oauth.revoke_consent(v.session, v.me, client_id)
    return redirect(v, "/account/apps")


async def _privacy(
    v: Visitor, *, status: int = 200, error: str | None = None, notice: str | None = None
) -> Response:
    rows = (
        await v.session.scalars(
            select(DsrRequest)
            .where(DsrRequest.user_id == v.me.id)
            .order_by(DsrRequest.created_at.desc())
        )
    ).all()
    exports = {
        r.id: files.signed_url(v.rt, r.export_file_id, 600, download=True)
        for r in rows
        if r.export_file_id
    }
    return render(
        v,
        "account/privacy.html",
        status=status,
        section="privacy",
        requests=rows,
        exports=exports,
        scheduled=next((r for r in rows if r.status == "scheduled"), None),
        error=error,
        notice=notice,
    )


@router.get("/account/privacy", response_model=None)
async def privacy(v: Visit, requested: str = "", cancelled: str = "") -> Response:
    if gate := _gate(v):
        return gate
    notice = None
    if requested:
        notice = v.t("privacy.delete_scheduled" if requested == "delete" else "privacy.requested")
    elif cancelled:
        notice = v.t("privacy.cancelled")
    return await _privacy(v, notice=notice)


@router.post("/account/privacy", response_model=None)
async def request_privacy(v: Visit, kind: Text, csrf: Text, confirm: OptText = "") -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    if kind == "delete" and confirm != v.me.email:
        return await _privacy(v, status=422, error=v.t("privacy.confirm_mismatch"))
    try:
        await consent.request_dsr(v.session, v.rt, kind=kind, user=v.me)
    except ProblemError as exc:
        if exc.code != "sole_owner":
            raise
        names = ", ".join(str(o["name"]) for o in exc.extra.get("orgs", []))
        return await _privacy(v, status=409, error=v.t("privacy.sole_owner", orgs=names))
    return redirect(v, f"/account/privacy?requested={'delete' if kind == 'delete' else '1'}")


@router.post("/account/privacy/{dsr_id}/cancel", response_model=None)
async def cancel_privacy(dsr_id: str, v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    await consent.cancel_dsr(v.session, user=v.me, dsr_id=dsr_id)
    return redirect(v, "/account/privacy?cancelled=1")


@router.get("/account/applications", response_model=None)
async def my_applications(v: Visit, withdrawn: str = "") -> Response:
    if gate := _gate(v):
        return gate
    rows = (
        await v.session.execute(
            select(MarketApplication, MarketJob, Org)
            .join(MarketJob, MarketJob.id == MarketApplication.job_id)
            .join(Org, Org.id == MarketApplication.org_id)
            .where(MarketApplication.user_id == v.me.id)
            .order_by(MarketApplication.created_at.desc())
        )
    ).all()
    return render(
        v,
        "account/applications.html",
        section="applications",
        rows=rows,
        steps=marketplace.STATUS_ORDER[:6],
        notice=v.t("market.withdrawn") if withdrawn else None,
    )


@router.post("/account/applications/{application_id}/withdraw", response_model=None)
async def withdraw(application_id: str, v: Visit, csrf: Text) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    application = await v.session.get(MarketApplication, application_id)
    if application is None:
        return redirect(v, "/account/applications")
    await marketplace.withdraw(v.session, application=application, user=v.me)
    return redirect(v, "/account/applications?withdrawn=1")


@router.get("/account/resume", response_model=None)
async def resume_page(v: Visit, saved: str = "") -> Response:
    if gate := _gate(v):
        return gate
    current = (
        await v.session.get(StoredFile, v.me.default_resume_file_id)
        if v.me.default_resume_file_id
        else None
    )
    return render(
        v,
        "account/resume.html",
        section="resume",
        current=current,
        notice=v.t("account.saved") if saved else None,
    )


@router.post("/account/resume", response_model=None)
async def upload_resume(v: Visit, csrf: Text, resume: Annotated[UploadFile, File()]) -> Response:
    check_csrf(v, csrf)
    if gate := _gate(v):
        return gate
    data = await resume.read(v.rt.settings.max_upload_bytes + 1)
    try:
        stored = await save_upload(
            v, data, resume.filename or "resume", resume.content_type or "application/octet-stream"
        )
    except ProblemError as exc:
        current = (
            await v.session.get(StoredFile, v.me.default_resume_file_id)
            if v.me.default_resume_file_id
            else None
        )
        return render(
            v,
            "account/resume.html",
            status=exc.status,
            section="resume",
            current=current,
            error=_error_text(v, exc),
        )
    v.me.default_resume_file_id = stored.id
    return redirect(v, "/account/resume?saved=1")


async def save_upload(v: Visitor, data: bytes, name: str, content_type: str) -> StoredFile:
    if len(data) > v.rt.settings.max_upload_bytes:
        raise ProblemError(413, "too_large", "the file is too large")
    sniffed = files.sniff(data, content_type) or content_type
    stored, _ = await files.create_upload(
        v.session,
        v.rt,
        org_id=None,
        product="core",
        name=name,
        content_type=sniffed,
        size=max(len(data), 1),
        owner_user_id=v.me.id,
    )
    return await files.receive_content(v.session, v.rt, stored, data)
