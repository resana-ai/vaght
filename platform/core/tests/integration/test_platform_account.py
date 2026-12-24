"""The account pages, ported from Kadr's platform tests: profile, notifications, working hours
and the calendar feed, the résumé, data requests, passwords, sessions, e-mailed sign-in codes,
password resets and connected apps."""

import re
import secrets

from stack import CSRF, DOCX, PASSWORD, Stack, csrf_of, make_resume

NEW_PASSWORD = f"Another-{secrets.token_urlsafe(16)}-42"
RESET_PASSWORD = f"Harbor-{secrets.token_urlsafe(16)}-7"


async def test_profile_notifications_calendar_and_resume(stack: Stack) -> None:
    tara = await stack.signup("tara", "Tara Bahrami")
    browser = tara.browser
    res = await stack.form(
        browser, "/account", "/account", {"name": "Tara B.", "locale": "en", "phone": "12"}
    )
    assert res.status_code == 422
    res = await stack.form(
        browser,
        "/account",
        "/account",
        {"name": "Tara Bahrami-Nik", "locale": "fa", "timezone": "Asia/Tehran"},
    )
    assert res.status_code == 303
    page = await browser.get("/account?lang=en")
    assert "Tara Bahrami-Nik" in page.text

    res = await stack.form(
        browser,
        "/account/notifications",
        "/account/notifications",
        {"kind_mention": "on", "kind_offer_decision": "on"},
    )
    assert res.status_code == 303
    page = (await browser.get("/account/notifications")).text
    assert re.search(r'name="kind_mention"[^>]*checked', page)
    assert not re.search(r'name="kind_approval_requested"[^>]*checked', page)

    week = {"timezone": "Asia/Tehran", "sat_on": "on", "sat_from": "10:00", "sat_to": "16:00"}
    res = await stack.form(browser, "/account/calendar", "/account/calendar", week)
    assert res.status_code == 303
    res = await stack.form(
        browser,
        "/account/calendar",
        "/account/calendar/time-off",
        {"start": "2026-11-10T09:00", "end": "2026-11-12T17:00", "note": "Conference"},
    )
    assert res.status_code == 303
    page = (await browser.get("/account/calendar")).text
    assert "Conference" in page
    assert 'value="10:00"' in page
    res = await stack.form(browser, "/account/calendar", "/account/calendar/feed", {})
    assert res.status_code == 303
    token = res.headers["location"].split("feed=")[1]
    feed = await browser.get(f"/calendar/feeds/{token}.ics")
    assert feed.status_code == 200
    assert "BEGIN:VCALENDAR" in feed.text
    assert (await browser.get("/calendar/feeds/not-a-token.ics")).status_code == 404
    res = await stack.form(browser, "/account/calendar", "/account/calendar/time-off/0/delete", {})
    assert res.status_code == 303
    assert "Conference" not in (await browser.get("/account/calendar")).text

    csrf = await stack.page(browser, "/account/resume")
    resume = make_resume("Tara Bahrami", tara.email, "09127773300")
    res = await browser.post(
        "/account/resume", data={"csrf": csrf}, files={"resume": ("tara.docx", resume, DOCX)}
    )
    assert res.status_code == 303
    assert "tara.docx" in (await browser.get("/account/resume")).text

    res = await stack.form(browser, "/account/privacy", "/account/privacy", {"kind": "access"})
    assert res.status_code == 303
    res = await stack.form(
        browser,
        "/account/privacy",
        "/account/privacy",
        {"kind": "delete", "confirm": "someone@else.example"},
    )
    assert res.status_code == 422
    assert "/account/privacy" in (await browser.get("/account/privacy")).text


async def test_passwords_sessions_codes_and_reset(stack: Stack) -> None:
    omid = await stack.signup("omidp", "Omid Parsa")
    first = omid.browser
    res = await stack.form(
        first,
        "/account/security",
        "/account/password",
        {"current_password": "wrong-password-123", "new_password": NEW_PASSWORD},
    )
    assert res.status_code in (400, 401, 403, 422)
    res = await stack.form(
        first,
        "/account/security",
        "/account/password",
        {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert res.status_code == 303
    assert res.headers["location"].endswith("/account/security?done=1")

    second = stack.browser()
    res = await stack.form(
        second, "/signin", "/signin", {"email": omid.email, "password": PASSWORD}
    )
    assert res.status_code == 401
    res = await stack.form(
        second, "/signin", "/signin", {"email": omid.email, "password": NEW_PASSWORD}
    )
    assert res.status_code == 303
    assert (await second.get("/account")).status_code == 200
    page = (await first.get("/account/security")).text
    others = set(re.findall(r"/account/sessions/(ses_[0-9A-Z]+)/revoke", page))
    assert others
    res = await stack.form(first, "/account/security", "/account/sessions/revoke-others", {})
    assert res.status_code == 303
    gone = await second.get("/account")
    assert gone.status_code == 303
    assert "/signin" in gone.headers["location"]

    third = stack.browser()
    csrf = await stack.page(third, "/signin")
    before = len(await stack.mail_to(omid.email))
    res = await third.post("/signin/code", data={"email": omid.email, "csrf": csrf})
    assert res.status_code == 200
    csrf = csrf_of(res.text)
    res = await third.post(
        "/signin/code/resend", data={"email": omid.email, "csrf": csrf, "purpose": "login"}
    )
    assert res.status_code in (200, 429)
    await stack.wait_mail(omid.email, after=before)
    latest = (await stack.mail_to(omid.email))[-1].code
    assert latest
    if match := CSRF.search(res.text):
        csrf = match.group(1)
    wrong = "000000" if latest != "000000" else "111111"
    res = await third.post(
        "/signin/code/verify",
        data={"email": omid.email, "code": wrong, "csrf": csrf, "purpose": "login"},
    )
    assert res.status_code in (400, 401, 422)
    csrf = csrf_of(res.text)
    res = await third.post(
        "/signin/code/verify",
        data={"email": omid.email, "code": latest, "csrf": csrf, "purpose": "login"},
    )
    assert res.status_code == 303
    assert (await third.get("/account")).status_code == 200

    fourth = stack.browser()
    before = len(await stack.mail_to(omid.email))
    res = await stack.form(fourth, "/forgot", "/forgot", {"email": omid.email})
    assert res.status_code == 200
    csrf = csrf_of(res.text)
    code = (await stack.wait_mail(omid.email, after=before)).code
    res = await fourth.post(
        "/reset",
        data={"email": omid.email, "code": code or "", "password": "short", "csrf": csrf},
    )
    assert res.status_code in (400, 422)
    csrf = csrf_of(res.text)
    res = await fourth.post(
        "/reset",
        data={"email": omid.email, "code": code or "", "password": RESET_PASSWORD, "csrf": csrf},
    )
    assert res.status_code == 303
    assert res.headers["location"].endswith("/account?reset=1")
    res = await stack.form(fourth, "/account", "/signout", {})
    assert res.status_code == 303
    assert (await fourth.get("/account")).status_code == 303
    res = await stack.form(
        fourth, "/signin", "/signin", {"email": omid.email, "password": RESET_PASSWORD}
    )
    assert res.status_code == 303


async def test_connected_apps_can_be_revoked(stack: Stack) -> None:
    nika = await stack.signup("nika", "Nika Farahani")
    assert (await nika.browser.get("/account/apps")).status_code == 200
    await stack.token("nika", actor="agent")
    page = (await nika.browser.get("/account/apps")).text
    assert "Resana Assistant" in page
    client_id = await stack.register_agent()
    res = await stack.form(nika.browser, "/account/apps", f"/account/apps/{client_id}/revoke", {})
    assert res.status_code == 303
    assert "Resana Assistant" not in (await nika.browser.get("/account/apps")).text
    assert (await nika.browser.get("/account/applications")).status_code == 200
    assert (await stack.browser().get("/signup")).status_code == 200
    assert (await stack.browser().get("/forgot")).status_code == 200
