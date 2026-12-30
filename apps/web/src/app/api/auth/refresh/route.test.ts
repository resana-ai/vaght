// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { OIDC_COOKIE, REFRESH_COOKIE, RENEWALS_COOKIE, SESSION_COOKIE } from "@/lib/constants";

vi.mock("next-intl/middleware", () => ({ default: () => () => new Response(null, { status: 200 }) as never }));
vi.mock("@/lib/keep-internal", () => ({ keepInternal: (response: Response) => response }));

const SITE = "http://site.test";
const PAGE = "/app";
let n = 0;
let core: ReturnType<typeof vi.fn<(url: string | URL, init?: RequestInit) => Promise<Response>>>;
const exchanges = () => core.mock.calls.filter(([url]) => String(url).endsWith("/oauth/token")).length;

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv("APP_URL", SITE);
  vi.stubEnv("OIDC_ISSUER", "http://core.test");
  vi.stubEnv("OIDC_PUBLIC_ISSUER", undefined);
  vi.stubEnv("SESSION_SECRET", "test-session-secret-test-session-secret");
  n = 0;
  core = vi.fn(async (url: string | URL) => {
    const path = new URL(url).pathname;
    if (path.includes("well-known"))
      return Response.json({
        authorization_endpoint: "http://core.test/oauth/authorize",
        token_endpoint: "http://core.test/oauth/token",
      });
    if (path !== "/oauth/token") return new Response(null, { status: 200 });
    n += 1;
    return Response.json({ access_token: `at${n}`, refresh_token: `rt${n}`, expires_in: 900 });
  });
  vi.stubGlobal("fetch", core);
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

/** Follows redirects as a browser does: a cookie goes only to addresses under its own path. */
async function browse(jar: Map<string, { value: string; path: string }>, start: string, refuses = false) {
  const [{ default: proxy }, { GET: refresh }, { GET: login }] = await Promise.all([
    import("@/proxy"),
    import("./route"),
    import("../login/route"),
  ]);
  let url = new URL(start, SITE);
  const seen: string[] = [];
  for (let step = 0; step < 20; step += 1) {
    seen.push(url.origin === SITE ? url.pathname : url.origin);
    if (url.origin !== SITE) break;
    const cookie = [...jar]
      .filter(([, c]) => url.pathname.startsWith(c.path))
      .map(([name, c]) => `${name}=${c.value}`)
      .join("; ");
    const request = new NextRequest(url, { headers: cookie ? { cookie } : {} });
    let response: Response;
    if (url.pathname === "/api/auth/refresh") response = await refresh(request);
    else if (url.pathname === "/api/auth/login") response = await login(request);
    else response = await proxy(request);
    for (const line of response.headers.getSetCookie()) {
      const [, name = "", value = ""] = /^([^=]+)=([^;]*)/.exec(line) ?? [];
      if (value) jar.set(name, { value, path: /Path=([^;]+)/.exec(line)?.[1] ?? "/" });
      else jar.delete(name);
    }
    const next =
      response.headers.get("location") ??
      (refuses && url.pathname === PAGE ? `/api/auth/refresh?returnTo=${PAGE}` : null);
    if (!next) break;
    url = new URL(next, SITE);
  }
  return { seen, url };
}

it("renews the session of a person whose access token ran out, although the page never sees the refresh token", async () => {
  const jar = new Map([[REFRESH_COOKIE, { value: "rt0", path: "/api/auth" }]]);
  const { seen, url } = await browse(jar, `${PAGE}?x=1`);
  expect(seen).toEqual([PAGE, "/api/auth/refresh", PAGE]);
  expect(url.search).toBe("?x=1");
  expect(jar.get(SESSION_COOKIE)?.value).toBe("at1");
  expect(jar.get(REFRESH_COOKIE)).toEqual({ value: "rt1", path: "/api/auth" });
});

it("sends somebody without a sign-in to Core, not in a circle", async () => {
  const { seen } = await browse(new Map(), PAGE);
  expect(seen).toEqual([PAGE, "/api/auth/refresh", "/api/auth/login", "http://core.test"]);
  expect(exchanges()).toBe(0);
});

it("renews through the configured service when Core advertises its public address", async () => {
  vi.stubEnv("OIDC_PUBLIC_ISSUER", "https://accounts.test/resana/");
  core.mockResolvedValueOnce(
    Response.json({
      authorization_endpoint: "https://accounts.test/resana/oauth/authorize",
      token_endpoint: "https://accounts.test/resana/oauth/token?version=1",
    }),
  );
  const jar = new Map([[REFRESH_COOKIE, { value: "rt0", path: "/api/auth" }]]);
  const { seen } = await browse(jar, PAGE);
  expect(seen).toEqual([PAGE, "/api/auth/refresh", PAGE]);
  expect(jar.get(SESSION_COOKIE)?.value).toBe("at1");
  expect(core.mock.calls.filter(([, init]) => init?.method === "POST").map(([url]) => url)).toEqual([
    "http://core.test/oauth/token?version=1",
  ]);
});

it("stops at a readable page when a page keeps refusing every new session", async () => {
  const jar = new Map([[REFRESH_COOKIE, { value: "rt0", path: "/api/auth" }]]);
  const { seen, url } = await browse(jar, PAGE, true);
  expect(url.search).toBe("?auth=failed");
  expect(seen.filter((path) => path === PAGE).length).toBe(4);
  expect(exchanges()).toBe(3);
  expect(jar.get(RENEWALS_COOKIE)?.path).toBe("/api/auth");
});

const ask = async (cookie: string) =>
  (await import("./route")).GET(new NextRequest(`${SITE}/api/auth/refresh?returnTo=${PAGE}`, { headers: { cookie } }));
const session = (response: Response) =>
  response.headers.getSetCookie().find((c) => c.startsWith(`${SESSION_COOKIE}=`)) ?? "";

it("uses a refresh token once when several pages are opened together", async () => {
  const answers = await Promise.all([1, 2, 3].map(() => ask(`${REFRESH_COOKIE}=rt0`)));
  answers.push(await ask(`${REFRESH_COOKIE}=rt0`)); // the request of a fourth page was already on its way
  expect(exchanges()).toBe(1);
  for (const answer of answers) expect(session(answer)).toContain(`${SESSION_COOKIE}=at1;`);
});

it("hands nothing out again after signing out", async () => {
  await ask(`${REFRESH_COOKIE}=rt0`);
  const { POST } = await import("../logout/route");
  await POST(
    new NextRequest(`${SITE}/api/auth/logout`, { method: "POST", headers: { cookie: `${REFRESH_COOKIE}=rt1` } }),
  );
  core.mockImplementation(async (url) =>
    String(url).includes("well-known")
      ? Response.json({
          authorization_endpoint: "http://core.test/oauth/authorize",
          token_endpoint: "http://core.test/oauth/token",
        })
      : new Response("no", { status: 400 }),
  );
  for (const old of ["rt0", "rt1"]) expect(session(await ask(`${REFRESH_COOKIE}=${old}`))).toBe("");
});

it("does not reopen the session when a token exchange finishes after sign-out", async () => {
  const { renew, forget } = await import("@/lib/renew");
  const endpoint = "http://core.test/oauth/token";
  const exchange = Promise.withResolvers<Response>();
  core.mockImplementationOnce(() => exchange.promise);
  const requests = [renew(endpoint, "pending"), renew(endpoint, "pending")];
  forget("pending");
  exchange.resolve(Response.json({ access_token: "late", refresh_token: "new" }));
  expect(await Promise.all(requests)).toEqual([null, null]);
  core.mockImplementationOnce(async () => new Response(null, { status: 400 }));
  expect(await renew(endpoint, "pending")).toBeNull();
  expect(exchanges()).toBe(2);
});

it("keeps the old credentials on an unreadable refresh response and retries next time", async () => {
  core.mockImplementationOnce(async () =>
    Response.json({
      authorization_endpoint: "http://core.test/oauth/authorize",
      token_endpoint: "http://core.test/oauth/token",
    }),
  );
  core.mockImplementationOnce(async () => Response.json({ access_token: 1 }));
  const started = Date.now();
  const first = await ask(`${REFRESH_COOKIE}=rt0`);
  // A login retry may remember the local page. No session cookie may change.
  const retry = first.cookies.get(OIDC_COOKIE + "_retry");
  expect(first.headers.getSetCookie()).toHaveLength(1);
  expect(retry).toMatchObject({ path: "/api/auth/login", httpOnly: true, sameSite: "lax", maxAge: 300 });
  const { unseal } = await import("@/lib/oidc");
  const saved = await unseal<{ resume: string; until: number }>(retry?.value);
  expect(saved?.resume).toBe(PAGE);
  expect(saved?.until).toBeGreaterThanOrEqual(started + 300_000);
  expect(saved?.until).toBeLessThanOrEqual(Date.now() + 300_000);
  expect(first.headers.get("location")).toBe(`${SITE}/?auth=failed`);
  expect(session(await ask(`${REFRESH_COOKIE}=rt0`))).toContain(`${SESSION_COOKIE}=`);
  expect(exchanges()).toBe(2);
});
