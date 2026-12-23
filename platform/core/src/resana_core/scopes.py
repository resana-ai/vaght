"""Core's own OAuth scopes, the scopes every Platform API route needs and the scope of each Core
MCP tool.

This module is the one place these tables live. :func:`resana_core.deps.caller` enforces the route
table for user and service tokens alike (403 ``insufficient_scope`` with ``WWW-Authenticate``),
the MCP gateway enforces the tool table, the OpenAPI document publishes the route table as each
operation's security requirement, ``docs/contract.md`` lists both, and tests walk the app's
routes so no ``/platform/v1`` route ships without an entry.

Scopes are ``core.<resource>:<action>``; ``:write`` includes ``:read`` of the same resource. The
``core.*`` scopes a client's manifest lists (by name) are its default scopes: a token request that
names no ``core.*`` scope, or asks for ``platform``, gets all of them except staff-only ones, which
a request must name.
"""

import re
from collections.abc import Iterable
from typing import Any, Final

PREFIX: Final = "/platform/v1"
PUBLIC: Final[tuple[str, ...]] = ()
PLATFORM: Final = "platform"  # asks for every core scope the client's manifest lists

# name -> (English, Persian) consent text; staff-only scopes are issued to Resana staff alone
CORE_SCOPES: Final[dict[str, tuple[str, str]]] = {
    "core.me:read": ("Read your Resana account", "خواندن حساب رسانای شما"),
    "core.me:write": ("Change your Resana account", "تغییر حساب رسانای شما"),
    "core.people:read": ("Read people's account details", "خواندن مشخصات حساب افراد"),
    "core.orgs:read": ("Read your organizations and their members", "خواندن سازمان‌ها و اعضای آن‌ها"),
    "core.orgs:write": ("Create and manage your organizations", "ساختن و مدیریت سازمان‌های شما"),
    "core.admin": ("Resana staff administration", "مدیریت کارکنان رسانا"),
    "core.authz:read": ("Check permissions", "بررسی دسترسی‌ها"),
    "core.authz:write": ("Record permission relations", "ثبت روابط دسترسی"),
    "core.otp:write": ("Send and check one-time codes", "ارسال و بررسی کدهای یک‌بارمصرف"),
    "core.grants:read": ("Check consent grants", "بررسی رضایت‌نامه‌ها"),
    "core.grants:write": ("Record and revoke consent grants", "ثبت و لغو رضایت‌نامه‌ها"),
    "core.dsr:write": ("Report the results of data requests", "گزارش نتیجهٔ درخواست‌های داده"),
    "core.billing:read": ("Read plans and entitlements", "خواندن طرح‌ها و سهمیه‌ها"),
    "core.billing:write": ("Report usage and start payments", "ثبت مصرف و شروع پرداخت"),
    "core.products:read": ("Read the product catalog", "خواندن فهرست محصولات"),
    "core.products:write": ("Register a product", "ثبت محصول"),
    "core.notifications:read": ("Read your notifications", "خواندن اعلان‌های شما"),
    "core.notifications:write": ("Send notifications", "ارسال اعلان"),
    "core.messages:read": ("Read message status and replies", "خواندن وضعیت و پاسخ پیام‌ها"),
    "core.messages:write": ("Send email and SMS", "ارسال ایمیل و پیامک"),
    "core.files:read": ("Read files", "خواندن فایل‌ها"),
    "core.files:write": ("Upload and delete files", "بارگذاری و حذف فایل‌ها"),
    "core.documents:use": ("Read and render documents", "خواندن و ساختن سندها"),
    "core.ai:use": ("Use Resana's AI models", "استفاده از مدل‌های هوش مصنوعی رسانا"),
    "core.ai:read": ("Read registered prompts", "خواندن پرامپت‌های ثبت‌شده"),
    "core.ai:write": ("Register prompts", "ثبت پرامپت"),
    "core.approvals:read": ("Read approval requests", "خواندن درخواست‌های تأیید"),
    "core.approvals:write": ("Ask for and decide approvals", "درخواست و تصمیم دربارهٔ تأییدها"),
    "core.agents:read": ("Read agent runs", "خواندن اجراهای عامل‌ها"),
    "core.agents:write": ("Start and steer agent runs", "شروع و هدایت اجرای عامل‌ها"),
    "core.sandboxes:read": ("Read sandboxes", "خواندن سندباکس‌ها"),
    "core.sandboxes:write": ("Run code in sandboxes", "اجرای کد در سندباکس‌ها"),
    "core.connections:read": ("Read connected accounts", "خواندن حساب‌های متصل"),
    "core.connections:write": ("Connect and disconnect accounts", "اتصال و قطع حساب‌ها"),
    "core.connectors:use": ("Act through connected accounts", "اقدام از طریق حساب‌های متصل"),
    "core.webhooks:read": ("Read webhook subscriptions", "خواندن اشتراک‌های وب‌هوک"),
    "core.webhooks:write": ("Manage webhook subscriptions", "مدیریت اشتراک‌های وب‌هوک"),
    "core.jobs:read": ("Search and read marketplace jobs", "جست‌وجو و خواندن آگهی‌های بازار کار"),
    "core.jobs:write": ("Publish and close marketplace jobs", "انتشار و بستن آگهی‌های بازار کار"),
    "core.applications:read": ("Read job applications", "خواندن درخواست‌های شغلی"),
    "core.applications:write": (
        "Send and update job applications",
        "ارسال و به‌روزرسانی درخواست‌های شغلی",
    ),
    "core.hires:read": ("Read hires another product recorded", "خواندن استخدام‌های ثبت‌شده"),
    "core.hires:write": ("Record hires", "ثبت استخدام"),
    "core.handoffs:read": ("Claim hand-offs", "دریافت انتقال‌ها"),
    "core.handoffs:write": ("Hand files to another product", "انتقال فایل به محصول دیگر"),
    "core.outreach:read": ("Read outreach sequences", "خواندن توالی‌های تماس"),
    "core.outreach:write": ("Run outreach sequences", "اجرای توالی‌های تماس"),
    "core.talent:read": ("Search the talent network", "جست‌وجوی شبکهٔ استعدادها"),
    "core.calendar:read": ("Read your availability", "خواندن زمان‌های آزاد شما"),
    "core.calendar:write": ("Change your availability", "تغییر زمان‌های آزاد شما"),
    "core.reference:read": ("Read reference data", "خواندن داده‌های مرجع"),
    "core.audit:read": ("Read the audit trail", "خواندن رد ممیزی"),
    "core.audit:write": ("Write to the audit trail", "ثبت در رد ممیزی"),
}
STAFF_ONLY: Final = frozenset({"core.admin"})

# Core MCP tool -> the scope its caller (the /mcp token, or the token that started an agent run)
# must hold
TOOL_SCOPES: Final[dict[str, str]] = {
    "core.whoami": "core.me:read",
    "core.list_products": "core.products:read",
    "core.search_jobs": "core.jobs:read",
    "core.search_talent": "core.talent:read",
    "core.get_profile": "core.talent:read",
    "core.match_score": "core.ai:use",
    "core.request_approval": "core.approvals:write",
    "core.list_approvals": "core.approvals:read",
    "core.start_agent_run": "core.agents:write",
    "core.get_agent_run": "core.agents:read",
    "core.remember": "core.agents:write",
    "core.recall": "core.agents:read",
    "core.run_code": "core.sandboxes:write",
}
# core scopes an agent or third-party MCP client may be granted: those of the Core tools
AGENT: Final = frozenset(TOOL_SCOPES.values())

_G, _P, _U, _D, _X = "GET", "POST", "PUT", "DELETE", "PATCH"

# (method, path under /platform/v1) -> the scopes the token must hold (all of them)
_TABLE: Final[dict[tuple[str, str], tuple[str, ...]]] = {
    # identity, people and organizations
    (_G, "/me"): ("core.me:read",),
    (_G, "/me/orgs"): ("core.me:read",),
    (_P, "/me/phone"): ("core.me:write",),
    (_P, "/me/phone/verify"): ("core.me:write",),
    (_P, "/me/dsr"): ("core.me:write",),
    (_G, "/me/dsr"): ("core.me:read",),
    (_P, "/me/dsr/{dsr_id}/cancel"): ("core.me:write",),
    (_G, "/me/network-profile"): ("core.me:read",),
    (_U, "/me/network-profile"): ("core.me:write",),
    (_D, "/me/network-profile"): ("core.me:write",),
    (_G, "/me/contact-requests"): ("core.me:read",),
    (_P, "/me/contact-requests/{request_id}/decision"): ("core.me:write",),
    (_P, "/orgs"): ("core.orgs:write",),
    (_G, "/users/{user_id}"): ("core.people:read",),
    (_G, "/orgs/{org_id}"): ("core.orgs:read",),
    (_G, "/orgs/{org_id}/members"): ("core.orgs:read",),
    (_P, "/orgs/{org_id}/invitations"): ("core.orgs:write",),
    (_D, "/orgs/{org_id}/invitations/{invitation_id}"): ("core.orgs:write",),
    (_X, "/orgs/{org_id}/members/{user_id}"): ("core.orgs:write",),
    (_D, "/orgs/{org_id}/members/{user_id}"): ("core.orgs:write",),
    (_P, "/orgs/{org_id}/close"): ("core.orgs:write",),
    (_P, "/orgs/{org_id}/verification"): ("core.orgs:write",),
    (_G, "/orgs/{org_id}/verification"): ("core.orgs:read",),
    (_G, "/orgs/{org_id}/products"): ("core.orgs:read",),
    (_U, "/orgs/{org_id}/products/{product}"): ("core.orgs:write",),
    (_D, "/orgs/{org_id}/products/{product}"): ("core.orgs:write",),
    (_U, "/orgs/{org_id}/members/{user_id}/product-roles"): ("core.orgs:write",),
    (_G, "/orgs/{org_id}/members/{user_id}/product-roles"): ("core.orgs:read",),
    (_P, "/admin/orgs/{org_id}/verification"): ("core.admin",),
    (_P, "/orgs/{org_id}/subscription"): ("core.admin",),
    # authorization and consent
    (_P, "/authz/check"): ("core.authz:read",),
    (_P, "/authz/relations"): ("core.authz:write",),
    (_D, "/authz/relations"): ("core.authz:write",),
    (_P, "/otp"): ("core.otp:write",),
    (_P, "/otp/{otp_id}/verify"): ("core.otp:write",),
    (_P, "/grants"): ("core.grants:write",),
    (_D, "/grants/{grant_id}"): ("core.grants:write",),
    (_G, "/grants/check"): ("core.grants:read",),
    (_P, "/dsr/{dsr_id}/result"): ("core.dsr:write",),
    # products, plans and billing
    (_G, "/capabilities"): ("core.products:read",),
    (_G, "/entitlements"): ("core.billing:read",),
    (_P, "/usage"): ("core.billing:write",),
    (_G, "/plans"): PUBLIC,
    (_P, "/checkout-sessions"): ("core.billing:write",),
    (_G, "/products"): ("core.products:read",),
    (_U, "/products/{product_id}"): ("core.products:write",),
    (_G, "/products/{product_id}"): PUBLIC,
    # notifications and messages
    (_P, "/notifications"): ("core.notifications:write",),
    (_G, "/notifications"): ("core.notifications:read",),
    (_P, "/notifications/read"): ("core.notifications:read",),
    (_P, "/messages"): ("core.messages:write",),
    (_G, "/messages/{message_id}"): ("core.messages:read",),
    (_P, "/inbound-addresses"): ("core.messages:write",),
    # files and documents
    (_P, "/files"): ("core.files:write",),
    (_P, "/files/direct"): ("core.files:write",),
    (_P, "/files/scan"): ("core.files:write",),
    (_U, "/files/{file_id}/content"): PUBLIC,  # a signed upload URL is the credential
    (_G, "/files/{file_id}/content"): ("core.files:read",),  # or a signed download URL
    (_G, "/files/{file_id}"): ("core.files:read",),
    (_G, "/files/{file_id}/url"): ("core.files:read",),
    (_G, "/files/{file_id}/text"): ("core.files:read",),
    (_D, "/files/{file_id}"): ("core.files:write",),
    (_P, "/documents/parse"): ("core.documents:use",),
    (_P, "/documents/render"): ("core.documents:use",),
    # marketplace, hires and hand-offs
    (_P, "/jobs"): ("core.jobs:write",),
    (_G, "/jobs/{job_id}"): ("core.jobs:read",),
    (_X, "/jobs/{job_id}"): ("core.jobs:write",),
    (_G, "/search/jobs"): ("core.jobs:read",),
    (_P, "/applications"): ("core.applications:write",),
    (_G, "/applications/{application_id}"): ("core.applications:read",),
    (_P, "/applications/{application_id}/status"): ("core.applications:write",),
    (_U, "/hires/{ref_id}"): ("core.hires:write",),
    (_G, "/products/{product}/hires/{ref_id}"): ("core.hires:read",),
    (_P, "/products/{product}/handoffs"): ("core.handoffs:write",),
    (_G, "/handoffs/{handoff_id}"): ("core.handoffs:read",),
    # outreach and the talent network
    (_P, "/sequences"): ("core.outreach:write",),
    (_G, "/sequences/{sequence_id}"): ("core.outreach:read",),
    (_X, "/sequences/{sequence_id}"): ("core.outreach:write",),
    (_P, "/sequences/{sequence_id}/enrollments/{enrollment_id}/stop"): ("core.outreach:write",),
    (_P, "/sequences/{sequence_id}/enrollments/{enrollment_id}/resume"): ("core.outreach:write",),
    (_P, "/suppressions"): ("core.outreach:write",),
    (_P, "/skills/normalize"): ("core.talent:read",),
    (_G, "/search/talent"): ("core.talent:read",),
    (_G, "/profiles/{profile_id}"): ("core.talent:read",),
    # integrations, calendar and webhooks
    (_G, "/connections"): ("core.connections:read",),
    (_P, "/connections"): ("core.connections:write",),
    (_D, "/connections/{connection_id}"): ("core.connections:write",),
    (_P, "/connectors/calendar/free_busy"): ("core.connectors:use",),
    (_P, "/connectors/{connection_id}/messages"): ("core.connectors:use",),
    (_P, "/connectors/{connection_id}/replies"): ("core.connectors:use",),
    (_P, "/connectors/{connection_id}/callback-answers"): ("core.connectors:use",),
    (_P, "/messenger/hook/ping"): ("core.connections:write",),
    (_G, "/messenger/hook/pings/{ping_id}"): ("core.connections:read",),
    (_P, "/connectors/{provider}/{action}"): ("core.connectors:use",),
    (_G, "/calendar/availability"): ("core.calendar:read",),
    (_U, "/calendar/availability"): ("core.calendar:write",),
    **{
        (method, f"/{alias}{tail}"): scopes
        for alias in ("webhooks", "webhook-subscriptions")
        for method, tail, scopes in (
            (_G, "", ("core.webhooks:read",)),
            (_P, "", ("core.webhooks:write",)),
            (_X, "/{sub_id}", ("core.webhooks:write",)),
            (_D, "/{sub_id}", ("core.webhooks:write",)),
            (_P, "/{sub_id}/test", ("core.webhooks:write",)),
        )
    },
    (_P, "/webhook-subscriptions/{sub_id}/rotate-secret"): ("core.webhooks:write",),
    (_G, "/webhook-subscriptions/{sub_id}/deliveries"): ("core.webhooks:read",),
    # reference data and audit
    (_G, "/reference/holidays"): ("core.reference:read",),
    (_G, "/reference/labor-law/packs"): ("core.reference:read",),
    (_G, "/reference/labor-law/packs/{version}"): ("core.reference:read",),
    (_P, "/reference/labor-law/packs"): ("core.admin",),
    (_P, "/audit/events"): ("core.audit:write",),
    (_G, "/audit/events"): ("core.audit:read",),
    (_P, "/audit"): ("core.audit:write",),
    # AI layer
    (_U, "/ai/prompts/{prompt_id:path}"): ("core.ai:write",),
    (_G, "/ai/prompts/{prompt_id:path}"): ("core.ai:read",),
    (_P, "/ai/chat/completions"): ("core.ai:use",),
    (_P, "/ai/openai/v1/chat/completions"): ("core.ai:use",),
    (_G, "/ai/openai/v1/models"): ("core.ai:use",),
    (_P, "/ai/completions"): ("core.ai:use",),
    (_P, "/ai/embeddings"): ("core.ai:use",),
    (_P, "/ai/rerank"): ("core.ai:use",),
    (_P, "/ai/audio/transcriptions"): ("core.ai:use",),
    (_P, "/match/score"): ("core.ai:use",),
    # approvals, policies and agents
    (_P, "/approvals"): ("core.approvals:write",),
    (_G, "/approvals"): ("core.approvals:read",),
    (_G, "/approvals/{approval_id}"): ("core.approvals:read",),
    (_P, "/approvals/{approval_id}/decision"): ("core.approvals:write",),
    (_P, "/approvals/{approval_id}/outcome"): ("core.approvals:write",),
    (_U, "/approvals/{approval_id}/outcome"): ("core.approvals:write",),
    (_P, "/policies/check"): ("core.approvals:read",),
    (_G, "/agents/definitions"): ("core.agents:read",),
    (_P, "/agents/runs"): ("core.agents:write",),
    (_G, "/agents/runs"): ("core.agents:read",),
    (_G, "/agents/runs/{run_id}"): ("core.agents:read",),
    (_X, "/agents/runs/{run_id}"): ("core.agents:write",),
    (_P, "/agents/runs/{run_id}/cancel"): ("core.agents:write",),
    (_P, "/agents/runs/{run_id}/messages"): ("core.agents:write",),
    (_G, "/agents/runs/{run_id}/steps"): ("core.agents:read",),
    (_G, "/agents/runs/{run_id}/stream"): ("core.agents:read",),
    (_G, "/agents/ledger"): ("core.agents:read",),
    (_P, "/agents/ledger"): ("core.agents:write",),
    (_G, "/agents/memory"): ("core.agents:read",),
    (_P, "/agents/memory"): ("core.agents:write",),
    (_U, "/agents/memory"): ("core.agents:write",),
    (_D, "/agents/memory/{item_id}"): ("core.agents:write",),
    (_G, "/agents/autonomy-profiles"): ("core.agents:read",),
    (_U, "/agents/autonomy-profiles/{agent}"): ("core.agents:write",),
    # sandboxes
    (_P, "/sandboxes"): ("core.sandboxes:write",),
    (_G, "/sandboxes"): ("core.sandboxes:read",),
    (_G, "/sandboxes/{sandbox_id}"): ("core.sandboxes:read",),
    (_P, "/sandboxes/run"): ("core.sandboxes:write",),
    (_P, "/sandboxes/{sandbox_id}/exec"): ("core.sandboxes:write",),
    (_U, "/sandboxes/{sandbox_id}/files"): ("core.sandboxes:write",),
    (_G, "/sandboxes/{sandbox_id}/files"): ("core.sandboxes:read",),
    (_D, "/sandboxes/{sandbox_id}"): ("core.sandboxes:write",),
}

ROUTE_SCOPES: Final[dict[tuple[str, str], tuple[str, ...]]] = {
    (method, PREFIX + path): scopes for (method, path), scopes in _TABLE.items()
}
# the same keyed by OpenAPI's path (``{prompt_id}`` for ``{prompt_id:path}``)
_DOCUMENTED: Final = {
    (method, re.sub(r"\{(\w+):\w+\}", r"{\1}", path)): scopes
    for (method, path), scopes in ROUTE_SCOPES.items()
}
# routes where a signed link (exp/sig) takes the place of a token
SIGNED: Final = frozenset({("GET", f"{PREFIX}/files/{{file_id}}/content")})


def required(method: str, path: str) -> tuple[str, ...] | None:
    """The scopes a route needs (``()`` for a public route), or None for a route the table does
    not know, which callers refuse."""
    return ROUTE_SCOPES.get(("GET" if method == "HEAD" else method, path))


def implied(scope: str) -> set[str]:
    """``scope`` and what it includes (``core.jobs:write`` includes ``core.jobs:read``)."""
    out = {scope}
    head, _, action = scope.rpartition(":")
    if head and action == "write":
        out.add(f"{head}:read")
    return out


def held(scopes: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for scope in scopes:
        out |= implied(scope)
    return out


def missing(needed: Iterable[str], scopes: Iterable[str]) -> list[str]:
    have = held(scopes)
    return [s for s in needed if s not in have]


def catalog() -> dict[str, dict[str, str]]:
    """Core's scopes in the shape :func:`resana_core.services.oauth.known_scopes` serves."""
    return {
        name: {
            "name": name,
            "description_en": en,
            "description_fa": fa,
            "product": "core",
            **({"staff_only": "true"} if name in STAFF_ONLY else {}),
        }
        for name, (en, fa) in CORE_SCOPES.items()
    }


def listed(patterns: Iterable[str]) -> list[str]:
    """The core scopes a client's manifest ``scopes`` names, in catalog order. Core scopes are
    listed by name; a pattern such as ``core.*`` lists none."""
    names = set(patterns)
    return [s for s in CORE_SCOPES if s in names]


def may_hold(scope: str, patterns: Iterable[str]) -> bool:
    """Whether a client listing ``patterns`` may be granted the core ``scope`` (a listed scope,
    or the ``:read`` a listed ``:write`` includes)."""
    return scope in CORE_SCOPES and scope in held(listed(patterns))


def defaults(patterns: Iterable[str]) -> list[str]:
    """The core scopes a client gets without naming any: those it lists, but never a staff-only
    one, which a request must name."""
    return [s for s in listed(patterns) if s not in STAFF_ONLY]


def named(scopes: Iterable[str]) -> bool:
    """Whether a token request names a core scope itself (it then gets those, not the defaults)."""
    return any(s in CORE_SCOPES for s in scopes)


def with_defaults(scopes: list[str], patterns: Iterable[str]) -> list[str]:
    """``scopes`` plus the client's default core scopes when ``scopes`` names none."""
    if named(scopes):
        return scopes
    return list(dict.fromkeys([*scopes, *defaults(patterns)]))


def security(method: str, path: str) -> list[dict[str, list[str]]] | None:
    """The OpenAPI security requirement of a Platform API operation (None outside the table)."""
    needed = _DOCUMENTED.get((method, path))
    if needed is None:
        return None
    if not needed:
        return []
    requirement = {"oauth2": list(needed)}
    return [{}, requirement] if (method, path) in SIGNED else [requirement]


def openapi(document: dict[str, Any], issuer: str) -> dict[str, Any]:
    """Adds Core's OAuth 2.0 scheme (every Core scope) and each Platform API operation's scopes
    to a generated OpenAPI document."""
    base = issuer.rstrip("/")
    names = {name: en for name, (en, _) in CORE_SCOPES.items()}
    components = document.setdefault("components", {})
    components.setdefault("securitySchemes", {})["oauth2"] = {
        "type": "oauth2",
        "description": "Core access tokens. A token needs every scope its operation lists; "
        "`:write` includes `:read` of the same resource.",
        "flows": {
            "authorizationCode": {
                "authorizationUrl": f"{base}/oauth/authorize",
                "tokenUrl": f"{base}/oauth/token",
                "refreshUrl": f"{base}/oauth/token",
                "scopes": names,
            },
            "clientCredentials": {"tokenUrl": f"{base}/oauth/token", "scopes": names},
        },
    }
    for path, item in document.get("paths", {}).items():
        for method, operation in item.items():
            if not isinstance(operation, dict):
                continue
            requirement = security(method.upper(), path)
            if requirement is not None:
                operation["security"] = requirement
    return document
