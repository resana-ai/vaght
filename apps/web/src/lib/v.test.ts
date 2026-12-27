import { beforeEach, describe, expect, it, vi } from "vitest";

const jar = new Map<string, string>();
const incoming = new Headers();
const redirect = vi.fn((to: string) => {
  throw new Error(`redirect:${to}`);
});
const notFound = vi.fn(() => {
  throw new Error("notFound");
});

vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => (jar.has(name) ? { value: jar.get(name) } : undefined),
    has: (name: string) => jar.has(name),
  }),
  headers: async () => incoming,
}));
vi.mock("next/navigation", () => ({ redirect, notFound }));
vi.mock("next-intl/server", () => ({ getLocale: async () => "fa" }));
vi.stubEnv("API_INTERNAL_URL", "http://api.test:9500");

const { ApiError, call, clientAddress, get, ifMatch, maybe, optional, unwrap } = await import("./v");
const { getMe, hasSession } = await import("./session");
const { pub } = await import("./pub");

const fetchMock = vi.fn();

function answer(status: number, body: unknown, headers: Record<string, string> = {}) {
  fetchMock.mockResolvedValueOnce(new Response(body === undefined ? null : JSON.stringify(body), { status, headers }));
}

beforeEach(() => {
  jar.clear();
  incoming.forEach((_, k) => incoming.delete(k));
  fetchMock.mockReset();
  redirect.mockClear();
  notFound.mockClear();
  vi.stubGlobal("fetch", fetchMock);
});

describe("calls to the API from the server", () => {
  it("sends the token, the organisation and the language, never to the browser", async () => {
    jar.set("vaght_session", "tok");
    jar.set("vaght_org", "org_1");
    answer(200, { items: [] }, { ETag: '"3"' });
    const result = await call<{ items: unknown[] }>("GET", "/v1/bookings", {
      query: { status: "confirmed", empty: "", none: undefined },
    });
    const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(url.toString()).toBe("http://api.test:9500/v1/bookings?status=confirmed");
    expect(init.headers).toMatchObject({
      Authorization: "Bearer tok",
      "X-Resana-Org": "org_1",
      "Accept-Language": "fa",
    });
    expect(result).toMatchObject({ ok: true, status: 200, etag: '"3"', data: { items: [] } });
  });

  it("posts JSON and keeps a problem document", async () => {
    answer(409, {
      type: "https://vaght.resana.ai/problems/slot-unavailable",
      title: "taken",
      status: 409,
      code: "slot_unavailable",
    });
    const result = await call("POST", "/v1/bookings", { body: { a: 1 } });
    const [, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(init.body).toBe('{"a":1}');
    expect(init.headers).toMatchObject({ "Content-Type": "application/json" });
    expect(result).toMatchObject({ ok: false, status: 409, problem: { code: "slot_unavailable" } });
  });

  it("survives a body that is not JSON", async () => {
    fetchMock.mockResolvedValueOnce(new Response("<html>", { status: 502 }));
    expect(await call("GET", "/v1/x")).toMatchObject({ ok: false, status: 502, problem: undefined });
  });

  it("a gone session signs in again, a missing thing is a 404, anything else is an error", async () => {
    answer(401, {});
    await expect(get("/v1/me")).rejects.toThrow("redirect:/api/auth/refresh");
    answer(404, {});
    await expect(get("/v1/x")).rejects.toThrow("notFound");
    answer(500, { title: "boom", status: 500, type: "t", code: "c" });
    await expect(get("/v1/x")).rejects.toBeInstanceOf(ApiError);
  });

  it("lets a page hide what the caller may not see", async () => {
    answer(403, {});
    expect(await maybe("/v1/reports")).toBeNull();
    expect(optional({ ok: true, status: 200, data: { a: 1 } })).toEqual({ a: 1 });
    expect(() => unwrap({ ok: false, status: 500 })).toThrow(ApiError);
  });

  it("quotes a version for If-Match and reads the forwarded address", async () => {
    expect(ifMatch(4)).toEqual({ "If-Match": '"4"' });
    incoming.set("x-forwarded-for", "10.1.2.3");
    expect(await clientAddress()).toBe("10.1.2.3");
  });
});

describe("the session", () => {
  it("knows whether there is a session cookie and who it is", async () => {
    expect(await hasSession()).toBe(false);
    jar.set("vaght_session", "tok");
    expect(await hasSession()).toBe(true);
    answer(200, { user_id: "usr_1", org_id: "org_1" });
    expect(await getMe()).toMatchObject({ user_id: "usr_1" });
    answer(401, {});
    expect(await getMe()).toBeNull();
    answer(503, {});
    await expect(getMe()).rejects.toThrow("Could not load the current user (503)");
  });
});

describe("the public API reads of the booking pages", () => {
  it("asks without a token, forwards the guest's address and returns the status", async () => {
    incoming.set("x-forwarded-for", "10.9.9.9");
    answer(200, { username: "negar" });
    const result = await pub<{ username: string }>("pages/negar", { tz: "Europe/Berlin", none: undefined });
    const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(url.toString()).toBe("http://api.test:9500/v1/public/pages/negar?tz=Europe%2FBerlin");
    expect((init.headers as Record<string, string>)["x-forwarded-for"]).toBe("10.9.9.9");
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
    expect(result).toMatchObject({ status: 200, body: { username: "negar" } });
  });

  it("does not call a page missing when the API is busy or down", async () => {
    for (const status of [429, 503]) {
      answer(status, {});
      await expect(pub("pages/negar")).rejects.toThrow(String(status));
    }
  });

  it("reads a root path and an empty answer", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 301, headers: { location: "/v1/public/pages/new" } }));
    const result = await pub("holidays", undefined, true);
    expect((fetchMock.mock.calls[0] as [URL])[0].pathname).toBe("/v1/holidays");
    expect(result).toMatchObject({ status: 301, body: {}, location: "/v1/public/pages/new" });
  });
});
