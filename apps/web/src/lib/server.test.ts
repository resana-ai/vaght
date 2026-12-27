import { describe, expect, it, vi } from "vitest";

const redirect = vi.fn((to: string) => {
  throw new Error(`redirect:${to}`);
});
const notFound = vi.fn(() => {
  throw new Error("notFound");
});
vi.mock("server-only", () => ({}));
vi.mock("next/navigation", () => ({ redirect, notFound }));
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("next-intl/server", () => ({ getLocale: async () => "en" }));

const { ApiError, ifMatch, optional, unwrap } = await import("./api/server");
const { isProblem } = await import("./api/client");
const { copilotUrl } = await import("./copilot");

const result = (status: number, data?: unknown) => ({ data, response: new Response(null, { status }) });

describe("the typed API client's helpers", () => {
  it("recognises a problem document", () => {
    expect(isProblem({ type: "t", status: 409 })).toBe(true);
    expect(isProblem({ title: "x" })).toBe(false);
    expect(isProblem(null)).toBe(false);
  });

  it("returns the body, signs in again on 401 and 404s on a missing thing", () => {
    expect(unwrap(result(200, { a: 1 }))).toEqual({ a: 1 });
    expect(() => unwrap(result(401))).toThrow("redirect:/api/auth/refresh");
    expect(() => unwrap(result(404))).toThrow("notFound");
  });

  it("raises an ApiError for anything else, with the problem and its status", () => {
    const failing = {
      error: { type: "t", title: "boom", status: 500, code: "c" },
      response: new Response(null, { status: 500 }),
    };
    try {
      unwrap(failing);
      expect.unreachable();
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as InstanceType<typeof ApiError>).status).toBe(500);
      expect((error as Error).message).toBe("boom");
    }
    expect(new ApiError(502).message).toBe("API request failed (502)");
  });

  it("hides what the caller may not see", () => {
    expect(optional(result(403))).toBeNull();
    expect(optional(result(404))).toBeNull();
    expect(optional(result(200, 7))).toBe(7);
  });

  it("quotes the version for If-Match", () => {
    expect(ifMatch(2)).toEqual({ "If-Match": '"2"' });
  });
});

describe("Core's Copilot address", () => {
  it("is read at request time and only http(s) is accepted", () => {
    vi.stubEnv("RESANA_COPILOT_URL", "http://core.localhost:8080/copilot");
    expect(copilotUrl()).toBe("http://core.localhost:8080/copilot");
    vi.stubEnv("RESANA_COPILOT_URL", "javascript:alert(1)");
    expect(copilotUrl()).toBeNull();
    vi.stubEnv("RESANA_COPILOT_URL", "");
    expect(copilotUrl()).toBeNull();
  });
});
