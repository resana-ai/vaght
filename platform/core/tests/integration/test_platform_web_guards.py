"""Who may open which page, ported from Kadr's platform tests: signed-out visitors are sent to
sign in, outsiders see no org, and members see and do only what their role allows."""

from stack import CSRF, Stack

ACCOUNT_PAGES = (
    "/account",
    "/account/security",
    "/account/notifications",
    "/account/calendar",
    "/account/apps",
    "/account/privacy",
    "/account/applications",
    "/account/resume",
)
ACCOUNT_ACTIONS = (
    "/account/sessions/ses_missing/revoke",
    "/account/sessions/revoke-others",
    "/account/calendar/time-off/0/delete",
    "/account/calendar/feed",
    "/account/apps/kadr-web/revoke",
    "/account/applications/mapp_missing/withdraw",
)
ORG_PAGES = ("", "/members", "/billing", "/integrations", "/verification", "/audit")


async def test_signed_out_visitors_are_sent_to_sign_in(stack: Stack) -> None:
    browser = stack.browser()
    csrf = await stack.page(browser, "/signin")
    for path in ACCOUNT_PAGES:
        res = await browser.get(path, params={"tab": "x"} if path == "/account" else None)
        assert res.status_code == 303, path
        assert res.headers["location"].startswith("/signin?next="), path
    for path in ACCOUNT_ACTIONS:
        res = await browser.post(path, data={"csrf": csrf})
        assert res.status_code == 303, path
        assert res.headers["location"].startswith("/signin"), path
    for suffix in ORG_PAGES:
        res = await browser.get(f"/orgs/{stack.org}{suffix}")
        assert res.status_code == 303, suffix
        assert "next=" in res.headers["location"]
    for suffix in (
        "/members/usr_x/remove",
        "/invitations/inv_x/revoke",
        "/integrations/conn_x/remove",
        "/close",
    ):
        res = await browser.post(f"/orgs/{stack.org}{suffix}", data={"csrf": csrf})
        assert res.status_code == 303, suffix
        assert res.headers["location"].startswith("/signin")


async def test_members_see_only_what_their_role_allows(stack: Stack) -> None:
    outsider = stack.people["parisa"].browser
    for suffix in ORG_PAGES:
        res = await outsider.get(f"/orgs/{stack.org}{suffix}")
        assert res.status_code == 404, suffix

    sara = stack.people["sara"].browser
    res = await sara.get(f"/orgs/{stack.org}/audit")
    assert res.status_code == 303
    assert res.headers["location"] == f"/orgs/{stack.org}"
    page = await sara.get(f"/orgs/{stack.org}/billing")
    assert page.status_code == 200
    match = CSRF.search(page.text)
    assert match
    res = await sara.post(
        f"/orgs/{stack.org}/billing/checkout",
        data={"plan_id": "kadr-team", "period": "monthly", "csrf": match.group(1)},
    )
    assert res.status_code == 303
    assert res.headers["location"] == f"/orgs/{stack.org}/billing"
    # only an owner may close the org, and only by typing its name
    res = await sara.post(
        f"/orgs/{stack.org}/close", data={"csrf": match.group(1), "confirm": "دیجی‌نو"}
    )
    assert res.status_code == 403

    owner = stack.people["negar"].browser
    res = await owner.get(f"/orgs/{stack.org}/audit", params={"product": "kadr"})
    assert res.status_code == 200
    for flag in ("created", "joined", "saved"):
        res = await owner.get(f"/orgs/{stack.org}", params={flag: "1"})
        assert res.status_code == 200, flag

    parisa = stack.people["parisa"]
    temp = await stack.invite(parisa, stack.other_org, "temp", "Temp Member", "viewer")
    csrf = await stack.page(temp.browser, f"/orgs/{stack.other_org}")
    res = await temp.browser.post(
        f"/orgs/{stack.other_org}/members/{temp.id}/remove", data={"csrf": csrf}
    )
    assert res.status_code == 303, res.text[:300]
    assert res.headers["location"] == "/account"
    res = await temp.browser.get(f"/orgs/{stack.other_org}")
    assert res.status_code == 404
