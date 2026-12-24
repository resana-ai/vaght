"""Sign-up and sign-in edge cases, ported from Kadr's platform tests: form validation, a second
sign-up with the same address, an address that is already taken, too many wrong codes, account
lockout, and codes and resets for addresses nobody owns."""

import secrets

from stack import PASSWORD, Stack


def wrong_code(real: str | None) -> str:
    return "000000" if real != "000000" else "111111"


async def test_sign_up_edge_cases(stack: Stack) -> None:
    browser = stack.browser()
    address = stack.address("edge")
    base = {"name": "Edge Person", "email": address, "password": PASSWORD}
    res = await stack.form(browser, "/signup", "/signup", base)
    assert res.status_code == 422
    res = await stack.form(
        browser, "/signup", "/signup", {**base, "email": "not-an-email", "accept": "yes"}
    )
    assert res.status_code == 422
    res = await stack.form(browser, "/signup", "/signup", {**base, "name": "E", "accept": "yes"})
    assert res.status_code == 422
    res = await stack.form(
        browser, "/signup", "/signup", {**base, "password": "password", "accept": "yes"}
    )
    assert res.status_code == 422

    before = len(await stack.mail_to(address))
    res = await stack.form(browser, "/signup", "/signup", {**base, "accept": "yes"})
    assert res.status_code == 200, res.text[:300]
    first = await stack.wait_mail(address, after=before)
    res = await stack.form(
        browser, "/signup", "/signup", {**base, "name": "Edge Person Again", "accept": "yes"}
    )
    assert res.status_code == 200
    second = await stack.wait_mail(address, after=before + 1)
    assert second.code
    assert second.code != first.code

    unverified = stack.browser()
    res = await stack.form(
        unverified, "/signin", "/signin", {"email": address, "password": PASSWORD}
    )
    assert res.status_code == 200
    assert 'name="purpose" value="verify"' in res.text

    sara = stack.people["sara"]
    taken = len(await stack.mail_to(sara.email))
    res = await stack.form(
        stack.browser(),
        "/signup",
        "/signup",
        {"name": "Imposter", "email": sara.email, "password": PASSWORD, "accept": "yes"},
    )
    assert res.status_code == 200
    notice = await stack.wait_mail(sara.email, after=taken)
    assert "/signin?email=" in notice.text

    verify = stack.browser()
    csrf = await stack.page(verify, "/signin")
    latest = await stack.wait_mail(address, after=before + 2)
    for _ in range(5):
        res = await verify.post(
            "/signin/code/verify",
            data={
                "email": address,
                "code": wrong_code(latest.code),
                "purpose": "verify",
                "csrf": csrf,
            },
        )
        assert res.status_code == 400, res.text[:200]
    res = await verify.post(
        "/signin/code/verify",
        data={"email": address, "code": latest.code or "", "purpose": "verify", "csrf": csrf},
    )
    assert res.status_code == 429


async def test_lockout_codes_and_resets_for_unknown_people(stack: Stack) -> None:
    person = await stack.signup("locker", "Lock Person")
    browser = stack.browser()
    for _ in range(8):
        res = await stack.form(
            browser, "/signin", "/signin", {"email": person.email, "password": f"{PASSWORD}-wrong"}
        )
        assert res.status_code == 401
    res = await stack.form(
        browser, "/signin", "/signin", {"email": person.email, "password": PASSWORD}
    )
    assert res.status_code == 423

    stranger = f"ghost.{secrets.token_hex(4)}@diginow.example"
    res = await stack.form(stack.browser(), "/signin", "/signin/code", {"email": stranger})
    assert res.status_code == 200
    assert await stack.mail_to(stranger) == []
    res = await stack.form(stack.browser(), "/forgot", "/forgot", {"email": stranger})
    assert res.status_code == 200
    assert await stack.mail_to(stranger) == []
    res = await stack.form(
        stack.browser(),
        "/forgot",
        "/reset",
        {"email": stranger, "code": "123456", "password": PASSWORD},
    )
    assert res.status_code == 410

    before = len(await stack.mail_to(person.email))
    reset = stack.browser()
    res = await stack.form(reset, "/forgot", "/forgot", {"email": person.email})
    assert res.status_code == 200
    mail = await stack.wait_mail(person.email, after=before)
    weak = await stack.form(
        reset,
        "/forgot",
        "/reset",
        {"email": person.email, "code": mail.code or "", "password": "password"},
    )
    assert weak.status_code == 422
    fresh = f"{PASSWORD}-new"
    res = await stack.form(
        reset,
        "/forgot",
        "/reset",
        {"email": person.email, "code": mail.code or "", "password": fresh},
    )
    assert res.status_code == 303
    res = await stack.form(
        stack.browser(), "/signin", "/signin", {"email": person.email, "password": fresh}
    )
    assert res.status_code == 303

    flood = f"flood.{secrets.token_hex(4)}@diginow.example"
    statuses = []
    for _ in range(6):
        res = await stack.form(
            stack.browser(),
            "/signup",
            "/signup",
            {"name": "Flood Person", "email": flood, "password": PASSWORD, "accept": "yes"},
        )
        statuses.append(res.status_code)
    assert statuses[:5] == [200] * 5
    assert statuses[5] == 429
