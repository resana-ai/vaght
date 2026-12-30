// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const SITE = "http://site.test";
const DISCOVERY = {
  authorization_endpoint: "http://core.test/oauth/authorize",
  token_endpoint: "http://core.test/oauth/token",
};

const privatePage = "/app/event-types/qa-private?tab=hours#availability";

it("signs in at the public Core address and exchanges the code at its service address", async () => {
  vi.stubEnv("OIDC_PUBLIC_ISSUER", "http://localhost:8080");
  const transport = vi.fn(async (url: string | URL, init?: RequestInit) => {
    if (String(url).endsWith("/.well-known/openid-configuration"))
      return Response.json({
        authorization_endpoint: "http://localhost:8080/oauth/authorize",
        token_endpoint: "http://localhost:8080/oauth/token",
      });
    if (init?.method === "POST" && String(url) === "http://core.test/oauth/token")
      return Response.json({ access_token: "qa.e30.local", expires_in: 900 });
    return new Response(null, { status: 503 });
  });
  vi.stubGlobal("fetch", transport);
  const { GET: login } = await import("@/app/api/auth/login/route");
  const { GET: callback } = await import("@/app/api/auth/callback/route");
  const { OIDC_COOKIE, SESSION_COOKIE } = await import("@/lib/constants");
  const response = await login(new NextRequest(SITE + "/api/auth/login?returnTo=/en/app"));
  const provider = new URL(response.headers.get("location") ?? "");
  expect(provider.origin).toBe("http://localhost:8080");
  const back = new URL("/api/auth/callback", SITE);
  back.searchParams.set("state", provider.searchParams.get("state") ?? "");
  back.searchParams.set("code", "qa");
  const done = await callback(
    new NextRequest(back, { headers: { cookie: `${OIDC_COOKIE}=${response.cookies.get(OIDC_COOKIE)?.value}` } }),
  );
  expect(done.headers.get("location")).toBe(SITE + "/en/app");
  expect(done.cookies.get(SESSION_COOKIE)?.httpOnly).toBe(true);
  expect(transport.mock.calls.filter(([, init]) => init?.method === "POST").map(([url]) => url)).toEqual([
    "http://core.test/oauth/token",
  ]);
});

it.each([
  ["https://identity.test", "https://other.test/oauth/token"],
  ["https://identity.test", "https://identity.test:444/oauth/token"],
  ["https://identity.test", "https://identity.test/other/token"],
  [undefined, "https://identity.test/oauth/token"],
])("keeps independent token endpoints intact for %s with %s", async (issuer, endpoint) => {
  vi.stubEnv("OIDC_PUBLIC_ISSUER", issuer);
  vi.stubGlobal("fetch", async () => Response.json({ ...DISCOVERY, token_endpoint: endpoint }));
  const { discover } = await import("@/lib/oidc");
  expect((await discover()).token_endpoint).toBe(endpoint);
});

it.each([
  [`/en${privatePage}`, "en"],
  [privatePage, "fa"],
  ["/en#help", "en"],
  ["/engineers?lang=en", "fa"],
])("keeps %s local across sign-in and requests only the page language", async (returnTo, locale) => {
  const issuer = vi.fn(async (url: string | URL, init?: RequestInit) => {
    if (String(url).includes("well-known")) return Response.json(DISCOVERY);
    if (init?.method === "POST") return Response.json({ access_token: "qa.e30.local", expires_in: 900 });
    return Response.json({ org_id: null, orgs: [] });
  });
  vi.stubGlobal("fetch", issuer);
  const { GET: login } = await import("@/app/api/auth/login/route");
  const { GET: callback } = await import("@/app/api/auth/callback/route");
  const { OIDC_COOKIE } = await import("@/lib/constants");
  const origin = SITE;
  const entry = new URL("/api/auth/login", origin);
  entry.searchParams.set("returnTo", returnTo);
  const response = await login(new NextRequest(entry));
  const provider = new URL(response.headers.get("location") ?? "");
  expect(provider.searchParams.get("ui_locales")).toBe(locale);
  expect(provider.searchParams.get("redirect_uri")).toBe(origin + "/api/auth/callback");
  expect(provider.searchParams.get("code_challenge_method")).toBe("S256");
  expect(provider.searchParams.has("returnTo")).toBe(false);
  expect(provider.href).not.toContain("qa-private");
  expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  expect(response.headers.get("cache-control")).toContain("no-store");
  const pending = response.cookies.get(OIDC_COOKIE);
  expect(pending?.httpOnly).toBe(true);
  const back = new URL("/api/auth/callback", origin);
  back.searchParams.set("state", provider.searchParams.get("state") ?? "");
  back.searchParams.set("code", "qa");
  const done = await callback(
    new NextRequest(back, {
      headers: { cookie: `${OIDC_COOKIE}=${pending?.value}` },
    }),
  );
  expect(done.headers.get("location")).toBe(origin + returnTo);
  expect(issuer.mock.calls.some(([url, init]) => (String(url) + String(init?.body)).includes("qa-private"))).toBe(
    false,
  );
});

it("offers a fresh local retry after discovery and exchange failures", async () => {
  const issuer = vi.fn(async (url: string | URL) =>
    String(url).includes("well-known") ? Response.json(DISCOVERY) : new Response(null, { status: 503 }),
  );
  issuer.mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", issuer);
  const { GET: login } = await import("@/app/api/auth/login/route");
  const { GET: callback } = await import("@/app/api/auth/callback/route");
  const { OIDC_COOKIE } = await import("@/lib/constants");
  const { unseal } = await import("@/lib/oidc");
  const origin = SITE;
  const entry = new URL("/api/auth/login", origin);
  const page = "/en" + privatePage;
  entry.searchParams.set("returnTo", page);
  const offline = await login(new NextRequest(entry));
  expect(offline.headers.get("location")).toBe(origin + "/en?auth=failed");
  const name = OIDC_COOKIE + "_retry";
  const saved = offline.cookies.get(name);
  expect(saved).toMatchObject({ httpOnly: true, maxAge: 300, path: "/api/auth/login", sameSite: "lax" });
  const retry = (value?: string) =>
    login(
      new NextRequest(origin + "/api/auth/login?retry=en", {
        headers: { cookie: `${name}=${value}` },
      }),
    );
  const next = await retry(saved?.value);
  expect(next.cookies.get(name)?.value).toBe("");
  const auth = new URL(next.headers.get("location") ?? "");
  expect(auth.searchParams.get("ui_locales")).toBe("en");
  expect(auth.href).not.toContain("qa-private");
  const pending = next.cookies.get(OIDC_COOKIE)?.value;
  expect(await unseal(pending)).toMatchObject({ returnTo: page });
  const back = new URL("/api/auth/callback", origin);
  back.searchParams.set("state", auth.searchParams.get("state") ?? "");
  back.searchParams.set("code", "test");
  const interrupted = await callback(new NextRequest(back, { headers: { cookie: `${OIDC_COOKIE}=${pending}` } }));
  expect(interrupted.headers.get("location")).toBe(origin + "/en?auth=failed");
  const final = await retry(interrupted.cookies.get(name)?.value);
  const fresh = new URL(final.headers.get("location") ?? "");
  expect(fresh.searchParams.get("state")).not.toBe(auth.searchParams.get("state"));
  expect(fresh.searchParams.get("code_challenge")).not.toBe(auth.searchParams.get("code_challenge"));
  expect(await unseal(final.cookies.get(OIDC_COOKIE)?.value)).toMatchObject({ returnTo: page });
});

it("ignores expired retry cookies and honors a new request or a language switch", async () => {
  const { OIDC_COOKIE } = await import("@/lib/constants");
  const { seal } = await import("@/lib/oidc");
  const { loginDestination } = await import("@/lib/sign-in-retry");
  const resume = "/en" + privatePage;
  const read = async (params: string, until: number) => {
    const cookie = OIDC_COOKIE + "_retry=" + (await seal({ resume, until }));
    return loginDestination(new NextRequest("http://site.test/api/auth/login?" + params, { headers: { cookie } }));
  };
  expect(await read("retry=en", 1)).not.toContain("qa-private");
  expect(await read("retry=fa", Date.now() + 60_000)).toBe(privatePage);
  expect(await read("returnTo=/en/fresh", Date.now() + 60_000)).toBe("/en/fresh");
});

it("preserves English on a fragment-only return and rejects authority-style paths", async () => {
  const { signInFailed, safeReturnTo } = await import("@/lib/oidc");
  expect(signInFailed("/en#help").pathname).toBe("/en");
  expect(safeReturnTo("//own.invalid/en")).toBe(safeReturnTo(null));
});

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv("APP_URL", SITE);
  vi.stubEnv("OIDC_ISSUER", "http://core.test");
  vi.stubEnv("OIDC_PUBLIC_ISSUER", undefined);
  vi.stubEnv("SESSION_SECRET", "test-session-secret-test-session-secret");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

it("says so when Core does not answer, and asks Core again the next time", async () => {
  const core = vi.fn(async () => Response.json(DISCOVERY));
  core
    .mockRejectedValueOnce(new TypeError("fetch failed"))
    .mockResolvedValueOnce(new Response("busy", { status: 503 }));
  vi.stubGlobal("fetch", core);
  const { GET } = await import("./login/route");
  const login = async (path: string) =>
    (await GET(new NextRequest(`${SITE}/api/auth/login?returnTo=${path}`))).headers.get("location");
  expect(await login("/en/somewhere")).toBe(`${SITE}/en?auth=failed`);
  expect(await login("/somewhere")).toBe(`${SITE}/?auth=failed`);
  expect(await login("/somewhere")).toContain("http://core.test/oauth/authorize");
});

it("comes back to a readable page when Core goes away in the middle of signing in", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string | URL) => {
      if (String(url).includes("well-known")) return Response.json(DISCOVERY);
      throw new TypeError("fetch failed");
    }),
  );
  const { seal } = await import("@/lib/oidc");
  const { OIDC_COOKIE } = await import("@/lib/constants");
  const { GET } = await import("./callback/route");
  const pending = await seal({ state: "s", verifier: "v", returnTo: "/en/somewhere" });
  const response = await GET(
    new NextRequest(`${SITE}/api/auth/callback?code=c&state=s`, { headers: { cookie: `${OIDC_COOKIE}=${pending}` } }),
  );
  expect(response.headers.get("location")).toBe(`${SITE}/en?auth=failed`);
});

it.each([
  ["does not answer", undefined, false],
  ["is failing", 503, false],
  ["is busy", 429, false],
  ["refuses the token", 400, true],
])("keeps the person signed in unless Core refuses the token: Core %s", async (_, status, forgotten) => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string | URL) => {
      if (String(url).includes("well-known")) return Response.json(DISCOVERY);
      if (!status) throw new TypeError("fetch failed");
      return new Response("no", { status });
    }),
  );
  const { REFRESH_COOKIE } = await import("@/lib/constants");
  const { GET } = await import("./refresh/route");
  const response = await GET(
    new NextRequest(`${SITE}/api/auth/refresh?returnTo=/somewhere`, {
      headers: { cookie: `${REFRESH_COOKIE}=still-good` },
    }),
  );
  const target = new URL(response.headers.get("location") ?? "");
  expect(target.pathname + target.search).toBe(forgotten ? "/api/auth/login?returnTo=%2Fsomewhere" : "/?auth=failed");
  const touched = response.headers.getSetCookie().some((c) => c.startsWith(`${REFRESH_COOKIE}=`));
  expect(touched).toBe(forgotten);
  if (!forgotten) {
    const { OIDC_COOKIE } = await import("@/lib/constants");
    const { unseal } = await import("@/lib/oidc");
    const retry = response.cookies.get(OIDC_COOKIE + "_retry");
    expect(await unseal(retry?.value)).toMatchObject({ resume: "/somewhere" });
  }
});

it.each([
  "/\t/evil.example",
  "/\n//evil.example",
  "/\r/evil.example",
  "//evil.example",
  "/\\evil.example",
  "https://evil.example",
  "//[",
  "/a\tb",
  "/a\\b",
  "",
])("never leaves this site for %j", async (value) => {
  const { safeReturnTo } = await import("@/lib/oidc");
  expect(new URL(safeReturnTo(value), SITE).origin).toBe(SITE);
  expect(safeReturnTo(value)).not.toBe(value || "x");
});

it("keeps a page of this site with its search", async () => {
  const { safeReturnTo } = await import("@/lib/oidc");
  expect(safeReturnTo("/en/account?tab=data")).toBe("/en/account?tab=data");
});

it("retries malformed discovery and never stores a malformed token response", async () => {
  const core = vi
    .fn()
    .mockResolvedValueOnce(Response.json({}))
    .mockResolvedValueOnce(Response.json(DISCOVERY))
    .mockResolvedValueOnce(Response.json({ access_token: "", expires_in: -1 }));
  vi.stubGlobal("fetch", core);
  const { discover, seal } = await import("@/lib/oidc");
  const { OIDC_COOKIE } = await import("@/lib/constants");
  const { GET } = await import("./callback/route");
  await expect(discover()).rejects.toThrow();
  const pending = await seal({ state: "s", verifier: "v", returnTo: "/en/private" });
  const response = await GET(
    new NextRequest(`${SITE}/api/auth/callback?code=c&state=s`, { headers: { cookie: `${OIDC_COOKIE}=${pending}` } }),
  );
  expect(response.headers.get("location")).toBe(`${SITE}/en?auth=failed`);
  const retry = OIDC_COOKIE + "_retry";
  expect(response.cookies.getAll()).toEqual([
    expect.objectContaining({ name: retry, httpOnly: true, path: "/api/auth/login", maxAge: 300 }),
  ]);
  const { unseal } = await import("@/lib/oidc");
  expect(await unseal(response.cookies.get(retry)?.value)).toEqual({
    resume: "/en/private",
    until: expect.any(Number),
  });
  expect(core).toHaveBeenCalledTimes(3);
  expect(core.mock.calls[2]?.[1]?.signal).toBeInstanceOf(AbortSignal);
});
