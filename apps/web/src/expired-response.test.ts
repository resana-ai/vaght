// @vitest-environment node
import { afterEach, expect, it, vi } from "vitest";
import { api } from "./lib/api/client";

const from = "x-resana-return-to";
const destination = "/fa/app/bookings?view=list&filter=1";
const hints = new Headers();
vi.mock("server-only", () => ({}));
vi.mock("next-intl/server", () => ({ getLocale: async () => "fa" }));
vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw new Error(url);
  },
}));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => ({ value: "unusable" }) }),
  headers: async () => hints,
}));
vi.mock("./lib/env", () => ({
  env: () => ({ API_INTERNAL_URL: "http://private.test" }),
}));

afterEach(() => {
  hints.delete(from);
  vi.unstubAllGlobals();
});

async function read() {
  const client = await api();
  // The request is handled by the test transport and never leaves the process.
  return (await client.GET("/v1/me")).response.status;
}

it("recovers a private link only for a rejected session", async () => {
  vi.stubGlobal("fetch", async () => new Response(null, { status: 401 }));
  expect(await read()).toBe(401);
  hints.set(from, destination);
  const target = "/api/auth/refresh?" + new URLSearchParams({ returnTo: destination }).toString();
  await expect(read()).rejects.toThrow(target);
  vi.stubGlobal("fetch", async () => new Response(null, { status: 403 }));
  expect(await read()).toBe(403);
});
