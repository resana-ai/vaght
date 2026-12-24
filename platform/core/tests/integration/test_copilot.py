"""The Copilot page in a real Chrome, driven by Playwright.

A person signs up through the web forms with the code Core mails them, creates an organization
and opens /copilot. The page signs in through Core's own OIDC (authorization code with PKCE, as
the first-party public client ``resana-copilot``), then starts the test product's ``send_offer``
playbook. A real ``resana-core agents`` process runs it against the test product's MCP server.
The approval card appears in the page; the person raises the salary and approves; the run
finishes and the test product holds the offer as the person approved it. The same page is then
read in Persian, right to left, from the link an approval notification carries.
"""

import asyncio
import contextlib
import os
import secrets
import shutil
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from harness import Core, free_port
from harness import authorize as authorize_code
from playwright.async_api import Browser, ConsoleMessage, Page, async_playwright, expect
from sqlalchemy import select

from resana_core.mcp.gateway import Principal
from resana_core.models import AgentRun, Approval, Membership, OAuthConsent, User

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(
        shutil.which("google-chrome") is None and shutil.which("google-chrome-stable") is None,
        reason="no Chrome on this machine for Playwright to drive",
    ),
]

AGENT = "testprod.offer_bot"


@pytest.fixture
async def browser() -> AsyncIterator[Browser]:
    async with async_playwright() as playwright:
        chrome = await playwright.chromium.launch(channel="chrome", headless=True)
        try:
            yield chrome
        finally:
            await chrome.close()


@pytest.fixture
async def agents(core_env: dict[str, str], tmp_path: Path) -> AsyncIterator[None]:
    """A real ``resana-core agents`` process on the test Core's database."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CORE_")}
    env.pop("OPENROUTER_API_KEY", None)  # a playbook of fixed steps never calls a model
    env.update(core_env)
    env.update({"CORE_AGENTS_POLL_SECONDS": "0.3", "CORE_AGENTS_SHUTDOWN_SECONDS": "2"})
    port = free_port()
    log = tmp_path / "agents.log"
    with log.open("wb") as out:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "resana_core",
            "agents",
            "--port",
            str(port),
            "--concurrency",
            "2",
            env=env,
            stdout=out,
            stderr=out,
        )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            for _ in range(300):
                with contextlib.suppress(httpx.HTTPError):
                    if (await http.get("/readyz")).status_code == 200:
                        break
                if process.returncode is not None:
                    break
                await asyncio.sleep(0.1)
            else:
                raise AssertionError("the agents process did not get ready")
        if process.returncode is not None:
            output = await asyncio.to_thread(log.read_text)
            raise AssertionError(f"the agents process exited: {output[-2000:]}")
        yield
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 15)
            except TimeoutError:
                process.kill()


async def _sign_up(core: Core, page: Page, name: str, email: str) -> None:
    """The sign-up form, the mailed code typed into its boxes, then the new-organization form."""
    await page.goto(f"{core.base_url}/signup?lang=en")
    await page.fill("#name", name)
    await page.fill("#email", email)
    await page.fill("#password", secrets.token_urlsafe(18) + "Aa1!")
    await page.check("input[name=accept]")
    await page.click("button[type=submit]")
    await expect(page.locator(".code-inputs input").first).to_be_visible()
    await core.deliver_mail()
    code = await core.mailpit.code_for(email)
    await page.locator(".code-inputs input").first.focus()
    await page.keyboard.type(code)  # the sixth digit submits the form
    await page.wait_for_url("**/orgs/new**")
    await page.fill("#name", f"{name} Co")
    await page.fill("#name_en", f"{name} Co")
    await page.click("button[type=submit]")
    await page.wait_for_url("**/orgs/org_*")


async def _person(core: Core, email: str) -> tuple[str, str]:
    async with core.rt.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.email == email))
        assert user is not None
        org_id = await session.scalar(
            select(Membership.org_id).where(Membership.user_id == user.id)
        )
    assert org_id is not None
    return user.id, org_id


async def _offers(core: Core, user_id: str, org_id: str) -> list[dict[str, Any]]:
    principal = Principal(user_id=user_id, org_id=org_id, agent=AGENT, client_id="kadr-web")
    outcome = await core.rt.ai.tools.call(principal, "testprod.list_offers", {})
    assert outcome.status == "ok", outcome
    return list(outcome.result["offers"])


async def test_copilot_signs_in_with_oidc_runs_a_playbook_and_takes_an_edited_approval(
    core: Core, testprod: str, agents: None, browser: Browser
) -> None:
    context = await browser.new_context(locale="en-GB")
    page = await context.new_page()
    problems: list[str] = []

    def console(message: ConsoleMessage) -> None:
        # any error fails the test, a Content-Security-Policy one (an invalid source) included
        if message.type == "error":
            problems.append(message.text)

    page.on("console", console)
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.set_default_timeout(30_000)
    email = f"copilot.{secrets.token_hex(4)}@resana.test"
    await _sign_up(core, page, "Copilot Owner", email)
    user_id, org_id = await _person(core, email)

    # /copilot sends the browser through /oauth/authorize and back to /copilot/callback
    trail: list[str] = []
    page.on("request", lambda request: trail.append(request.url))
    await page.goto(f"{core.base_url}/copilot?lang=en")
    await expect(page.locator("#cp-work")).to_be_visible()
    await page.wait_for_url("**/copilot?lang=en")
    authorize = next(u for u in trail if "/oauth/authorize?" in u)
    assert "client_id=resana-copilot" in authorize
    assert "code_challenge_method=S256" in authorize
    assert any("/copilot/callback?code=" in u for u in trail)
    assert any(u.endswith("/oauth/token") for u in trail)
    token = await page.evaluate("JSON.parse(sessionStorage.getItem('resana.copilot.token')).access")
    claims = await core.rt.keys.verify(token, audience="resana")
    assert (claims["sub"], claims["azp"], claims["resana_actor"]) == (
        user_id,
        "resana-copilot",
        "user",
    )
    async with core.rt.sessionmaker() as session:
        assert await session.get(OAuthConsent, (user_id, "resana-copilot")) is not None
    await expect(page.locator("#cp-org")).to_have_value(org_id)
    # the copilot's token may not manage the org (no core.orgs:write) ...
    refused = await core.http.put(
        f"/platform/v1/orgs/{org_id}/products/testprod",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "CORE_INSUFFICIENT_SCOPE"
    # ... so the owner installs the test product through Kadr, in the same browser session, so
    # the product's service token may act in the new org
    cookies = {c["name"]: c["value"] for c in await context.cookies() if c.get("value")}
    async with httpx.AsyncClient(base_url=core.base_url, cookies=cookies) as session_browser:
        kadr_token = await authorize_code(core, session_browser, "kadr-web")
    installed = await core.http.put(
        f"/platform/v1/orgs/{org_id}/products/testprod",
        headers={"Authorization": f"Bearer {kadr_token}"},
    )
    assert installed.status_code == 201, installed.text

    # start the playbook from the form
    await page.select_option("#cp-agent", AGENT)
    await page.select_option("#cp-playbook", "send_offer")
    await expect(page.locator("#cp-message-field")).to_be_hidden()
    await page.fill("#cp-in-job_id", "job_backend")
    await page.fill("#cp-in-candidate", "Sara Rahimi")
    await page.fill("#cp-in-salary", "900")
    await page.click("#cp-start-button")

    # the run pauses at the outward step and the approval card shows up in the page
    card = page.locator(".cp-approval")
    await expect(card).to_be_visible(timeout=60_000)
    await expect(page.locator("#cp-run")).to_have_attribute("data-status", "awaiting_approval")
    await expect(card.locator("h3")).to_have_text("Offer bot wants to run testprod.send_offer")
    await expect(card.locator(".badge")).to_have_text("Reaches outside")
    await expect(card.locator("[data-field=candidate]")).to_have_value("Sara Rahimi")
    await expect(page.locator("#cp-steps [data-kind=tool_result]")).to_have_count(2)
    run_id = page.url.split("run=")[1]
    async with core.rt.sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
    assert run is not None
    assert (run.agent, run.on_behalf_of, run.requested_by) == (AGENT, user_id, user_id)
    assert await _offers(core, user_id, org_id) == []  # nothing went out yet

    await card.locator("[data-field=salary]").fill("950")
    await card.locator("textarea:not([data-field])").fill("Raised after the call")
    await card.locator("[data-decision=approve]").click()
    await expect(card).to_have_text("Your decision is recorded.")
    await expect(page.locator("#cp-run")).to_have_attribute(
        "data-status", "succeeded", timeout=60_000
    )
    await expect(page.locator("#cp-run-meta .badge")).to_have_text("Done")
    await expect(page.locator("#cp-steps [data-kind=tool_result]")).to_have_count(4)

    offers = await _offers(core, user_id, org_id)
    assert [(o["candidate"], o["salary"]) for o in offers] == [("Sara Rahimi", 950)]
    async with core.rt.sessionmaker() as session:
        approval = await session.scalar(select(Approval).where(Approval.run_id == run_id))
    assert approval is not None
    assert (approval.status, approval.decided_by) == ("approved", user_id)
    assert approval.edited_payload["salary"] == 950
    assert approval.note == "Raised after the call"

    # the link an approval notification carries, read in Persian
    await page.goto(f"{core.base_url}/copilot?approval={approval.id}&lang=fa")
    await expect(page.locator("html")).to_have_attribute("dir", "rtl")
    await expect(page.locator("html")).to_have_attribute("lang", "fa")
    await expect(page.locator("h1.section-title")).to_have_text("دستیار")
    await expect(page.locator("#cp-run")).to_have_attribute("data-status", "succeeded")
    await expect(page.locator("#cp-run-meta .badge")).to_have_text("انجام شد")
    await expect(page.locator("#cp-steps [data-kind=tool_result]").first).to_contain_text(
        "نتیجهٔ testprod.list_jobs"
    )
    assert page.url.endswith(f"/copilot?run={run_id}")
    direction = await page.evaluate(
        "getComputedStyle(document.querySelector('.cp-layout')).direction"
    )
    assert direction == "rtl"
    assert problems == [], problems
    await context.close()
