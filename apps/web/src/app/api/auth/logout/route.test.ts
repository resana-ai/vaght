// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { OIDC_COOKIE, ORG_COOKIE, REFRESH_COOKIE, RENEWALS_COOKIE, SESSION_COOKIE } from "@/lib/constants";

const SITE = "http://site.test";
const CORE = "http://core.test";

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv("APP_URL", SITE);
  vi.stubEnv("OIDC_ISSUER", CORE);
  vi.stubEnv("OIDC_PUBLIC_ISSUER", undefined);
  vi.stubEnv("SESSION_SECRET", "test-session-secret-test-session-secret");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

async function signOut(
  core: (url: string, init?: RequestInit) => Promise<Response>,
  cookie = `${SESSION_COOKIE}=at; ${REFRESH_COOKIE}=rt; ${ORG_COOKIE}=org_1`,
) {
  const asked = vi.fn((url: string | URL, init?: RequestInit) => core(String(url), init));
  vi.stubGlobal("fetch", asked);
  const { POST } = await import("./route");
  const response = await POST(new NextRequest(`${SITE}/api/auth/logout`, { method: "POST", headers: { cookie } }));
  return {
    response,
    revoked: asked.mock.calls.filter(([url]) => String(url) === `${CORE}/oauth/revoke`),
    set: response.headers.getSetCookie(),
  };
}

const discovery = () =>
  Response.json({
    authorization_endpoint: `${CORE}/a`,
    token_endpoint: `${CORE}/t`,
    end_session_endpoint: `${CORE}/oauth/logout`,
  });

/** A browser removes a cookie only when it is cleared on the path it was set on. */
function expectForgotten(set: string[]) {
  const line = (name: string) => set.find((c) => c.startsWith(`${name}=;`)) ?? "";
  expect(line(SESSION_COOKIE)).toMatch(/Path=\/;/);
  expect(line(REFRESH_COOKIE)).toMatch(/Path=\/api\/auth;/);
  expect(line(ORG_COOKIE)).toMatch(/Path=\/;/);
  expect(line(OIDC_COOKIE)).toContain("Path=/api/auth;");
  expect(line(RENEWALS_COOKIE)).toContain("Path=/api/auth;");
  for (const name of [SESSION_COOKIE, REFRESH_COOKIE, ORG_COOKIE, OIDC_COOKIE, RENEWALS_COOKIE])
    expect(line(name)).toMatch(/Expires=Thu, 01 Jan 1970|Max-Age=0/);
}

it("ends the thirty-day renewal at Core and forgets every cookie", async () => {
  const { response, revoked, set } = await signOut(async (url) =>
    url.includes("well-known") ? discovery() : new Response(null, { status: 200 }),
  );
  expect(revoked).toHaveLength(1);
  const init = revoked[0]?.[1];
  expect(init?.method).toBe("POST");
  const sent = new URLSearchParams(String(init?.body));
  expect(sent.get("token")).toBe("rt");
  expect(sent.get("token_type_hint")).toBe("refresh_token");
  expect(sent.get("client_id")).toBeTruthy();
  expect(response.status).toBe(303);
  expect(response.headers.get("location")).toContain(`${CORE}/oauth/logout`);
  expectForgotten(set);
});

it("asks Core for nothing to end when there is no renewal", async () => {
  const { revoked, set } = await signOut(async () => discovery(), `${SESSION_COOKIE}=at`);
  expect(revoked).toHaveLength(0);
  expectForgotten(set);
});

it("signs out here when Core refuses the connection", async () => {
  const { response, set } = await signOut(async () => {
    throw new TypeError("fetch failed");
  });
  expect(response.headers.get("location")).toBe(`${SITE}/`);
  expectForgotten(set);
});

it("signs out here within a few seconds when Core stays silent", async () => {
  const started = Date.now();
  const { response, revoked, set } = await signOut(
    (_, init) =>
      new Promise((_resolve, reject) =>
        init?.signal?.addEventListener("abort", () => reject(new DOMException("late", "TimeoutError"))),
      ),
  );
  expect(Date.now() - started).toBeLessThan(4500);
  expect(revoked).toHaveLength(1);
  expect(response.status).toBe(303);
  expect(response.headers.get("location")).toBe(`${SITE}/`);
  expectForgotten(set);
}, 10_000);
