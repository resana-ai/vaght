"""Sign-in and consent in a real Chrome, which enforces Content-Security-Policy form-action on
every redirect that follows a form submission.

Each Core page's form-action names only where its forms can end. A loopback app (a native client
registered through dynamic registration, listening on 127.0.0.1) asks to sign a person in. The
first time, the sign-in form leads to the consent page and the consent form redirects to the app.
The second time, in a fresh browser, the sign-in form's answer goes straight on through
/oauth/authorize to the app. Both chains reach the app with a code, and Chrome reports no policy
violation on the way.
"""

import asyncio
import contextlib
import shutil
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from playwright.async_api import ConsoleMessage, async_playwright
from stack import PASSWORD, Stack, pkce

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(
        shutil.which("google-chrome") is None and shutil.which("google-chrome-stable") is None,
        reason="no Chrome on this machine for Playwright to drive",
    ),
]

APP_PAGE = b"<!doctype html><html><head><title>Loopback app</title></head><body>ok</body></html>"


@contextlib.asynccontextmanager
async def loopback_app() -> AsyncIterator[str]:
    """A native app's loopback listener (RFC 8252 section 7.3): it answers any request with a
    small page, and yields its redirect_uri."""

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                + f"Content-Length: {len(APP_PAGE)}\r\nConnection: close\r\n\r\n".encode()
                + APP_PAGE
            )
            await writer.drain()
        except asyncio.IncompleteReadError, ConnectionError:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        yield f"http://127.0.0.1:{port}/callback"


async def test_sign_in_and_consent_forms_reach_the_app(stack: Stack) -> None:
    sara = stack.people["sara"]
    async with loopback_app() as callback, async_playwright() as playwright:
        res = await stack.api().post(
            "/oauth/register",
            json={
                "client_name": "Loopback Browser Tool",
                "redirect_uris": [callback],
                "token_endpoint_auth_method": "none",
            },
        )
        assert res.status_code == 201, res.text
        tool = res.json()["client_id"]
        chrome = await playwright.chromium.launch(channel="chrome", headless=True)
        try:
            for attempt in ("asks for consent", "already consented"):
                context = await chrome.new_context()  # no cookies: signed out
                page = await context.new_page()
                errors: list[str] = []

                def on_console(message: ConsoleMessage, errors: list[str] = errors) -> None:
                    if message.type == "error":
                        errors.append(message.text)

                page.on("console", on_console)
                _, challenge = pkce()
                query = urlencode(
                    {
                        "response_type": "code",
                        "client_id": tool,
                        "redirect_uri": callback,
                        "scope": "openid profile",
                        "state": f"browser-{attempt[0]}",
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                    }
                )
                await page.goto(f"{stack.url}/oauth/authorize?{query}")
                await page.wait_for_url("**/signin?*")
                await page.fill("#email", sara.email)
                await page.fill("#password", PASSWORD)
                await page.click('form[action="/signin"] button[type="submit"]')
                if attempt == "asks for consent":
                    await page.wait_for_url("**/oauth/authorize?*")
                    assert "Loopback Browser Tool" in await page.content()
                    await page.click('button[name="decision"][value="allow"]')
                await page.wait_for_url(f"{callback}?*", timeout=15_000)
                params = parse_qs(urlsplit(page.url).query)
                assert params["state"] == [f"browser-{attempt[0]}"], attempt
                assert params["code"][0], attempt
                assert await page.title() == "Loopback app"
                assert errors == [], (attempt, errors)
                await context.close()
        finally:
            await chrome.close()
