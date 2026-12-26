"""Read each Shared service through Core's federation in an isolated integration run.

Use Core's integration harness with booking.py copied as shared_product.py. Resolve
the five <product>-api aliases to 127.0.0.1 in the isolated sandbox, disable proxies
for those names, and use distinct empty <PRODUCT>_TEST_POSTGRES databases. The test
serially starts migrated product APIs and exercises their normal MCP host allowlists.
"""

import os
import secrets
import socket
from pathlib import Path

import pytest
import shared_product
from harness import Core, new_org, sign_up
from resana_core.mcp.federation import Federation
from resana_core.mcp.tokens import delegated_token

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def manifests(manifests: Path) -> Path:
    """Enable the optional Sohbat read tool only in Core's temporary test manifests."""
    path = manifests / "sohbat.yaml"
    path.write_text(
        path.read_text().replace(
            "  list_interviews: read\n", "  list_interviews: read\n  search_records: read\n"
        )
    )
    return manifests


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("name", "tool", "args", "key"),
    [
        ("vaght", "list_bookings", {"role": "host"}, "items"),
        ("sohbat", "list_interviews", {"status": "open"}, "items"),
        ("tavan", "list_assessments", {"status": "active"}, "items"),
        ("tik", "list_verification_packages", {}, "packages"),
        ("shafaf", "get_salary_benchmark", {"role": "backend-developer"}, None),
    ],
)
async def test_shared_reads(
    core: Core,
    manifests: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    tool: str,
    args: dict[str, str],
    key: str | None,
) -> None:
    assert core.rt.settings.env == "test"
    for prefix in ("CORE", name.upper()):
        assert "test" in os.environ[f"{prefix}_TEST_POSTGRES"].rsplit("/", 1)[1]
    host = f"{name}-api"
    assert {addr[4][0] for addr in socket.getaddrinfo(host, 8000)} == {"127.0.0.1"}
    monkeypatch.setattr(shared_product, "free_port", lambda: 8000)
    owner = await sign_up(core, "MCP Review " + name)
    try:
        org = await new_org(core, owner, "Review " + name + secrets.token_hex(4))
        subject = {"sub": owner.user_id, "org_id": org, "scope": "core.agents:write"}
        client_id = name if name in ("tik", "shafaf") else name + "-api"
        options = {
            "PLATFORM_CLIENT_ID": client_id,
            "PLATFORM_CLIENT_SECRET": client_id + "-dev-secret",
        }
        if name == "tavan":
            options["SANDBOX_MODE"] = "off"
        if name == "sohbat":
            origin = (await core.rt.registry()).products[name].public_url
            assert origin
            options["WEB_URL"] = origin
            options["MANIFEST_PATH"] = str(manifests / "sohbat.yaml")
        async with shared_product.product(name, core, **options) as (client, _):
            async with core.rt.sessionmaker() as db:
                token = await delegated_token(
                    db,
                    core.rt,
                    subject=subject,
                    product=name,
                    run_id=None,
                    agent="resana.hire_copilot",
                )
            federation = Federation(core.rt.settings)
            url = f"http://{host}:8000/mcp/"
            tools = await federation.list_tools(name, url, token)
            assert tool in {item.name for item in tools}
            result = await federation.call_tool(name, url, token, tool, args)
            if key is None:
                # A real role must resolve but a new database cannot publish salary estimates.
                assert result.is_error and "cell-below-threshold" in str(result.content)
            else:
                assert not result.is_error
                assert key in (result.structured_content or {})

            assert "search_records" in {item.name for item in tools}
            if name == "sohbat":
                title = "Customer Response Drill " + secrets.token_hex(4)
                created = await federation.call_tool(
                    name,
                    url,
                    token,
                    "create_interview_kit",
                    {"title": title, "kit_template_id": "customer_support", "language": "en"},
                )
                assert not created.is_error
                draft = created.structured_content or {}
                assert draft["status"] == "draft"
                # Prove the signed-in Core page resolves the new record via its own
                # gateway and validates the product origin before rendering the link.
                page = await owner.browser.get(
                    "/search",
                    params={"q": "Response Drill", "kind": "product:sohbat", "org": org},
                )
                assert page.status_code == 200
                assert 'data-product="sohbat"' in page.text
                assert title in page.text
                assert f'href="{draft["edit_url"]}"' in page.text
                assert 'data-product="vaght"' not in page.text

            # Reuse the same signed delegation with a different workspace header.
            denied = await client.post(
                "/mcp/",
                headers={
                    "Host": f"{host}:8000",
                    "Accept": "application/json, text/event-stream",
                    "Authorization": "Bearer " + token,
                    "X-Resana-Org": "org_other",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": args},
                },
            )
            assert denied.status_code == 200
            assert denied.json()["result"]["isError"]
            assert "org-mismatch" in denied.text
    finally:
        await owner.browser.aclose()
