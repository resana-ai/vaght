// @vitest-environment node
import { NextRequest } from "next/server";
import { expect, it } from "vitest";
import proxy from "./proxy";
import { SESSION_COOKIE } from "./lib/constants";

const from = "x-resana-return-to";
const path = "/en/app/bookings?stage=offer&status=1&status=2";
const origin = "http://localhost:3000";

it("replaces a spoofed hint with the private page for server-side 401 recovery", async () => {
  const cookie = SESSION_COOKIE + "=expired";
  const request = new NextRequest(origin + path + "&_rsc=transport", {
    headers: { cookie, [from]: "/account", "accept-language": "en" },
  });
  const response = await proxy(request);
  expect(response.headers.get("x-middleware-request-" + from)).toBe(path);
  expect(response.headers.get(from)).toBeNull();
});

it("strips the client hint on public pages", async () => {
  const request = new NextRequest(origin + "/", { headers: { [from]: "/account" } });
  expect((await proxy(request)).headers.get("x-middleware-request-" + from)).toBeNull();
});

it("returns by GET without replaying an expired submission or the flight query", async () => {
  const response = await proxy(new NextRequest(origin + path + "&_rsc=transport", { method: "POST" }));
  expect(response.status).toBe(303);
  const login = new URL(response.headers.get("location")!);
  expect(login.pathname).toBe("/api/auth/refresh");
  expect(login.searchParams.get("returnTo")).toBe(path);
});

it("gates all signed-in sections with or without a locale prefix", async () => {
  const pages: string[] = ["app", "ops", "me"];
  expect(pages.length).toBeGreaterThan(2);
  for (const page of pages) {
    for (const prefix of ["/en", "/fa", ""]) {
      const address = prefix + "/" + page + "?source=assistant";
      const response = await proxy(new NextRequest(origin + address));
      expect(response.status, address).toBe(307);
      const login = new URL(response.headers.get("location")!);
      expect(login.pathname, address).toBe("/api/auth/refresh");
      expect(login.searchParams.get("returnTo"), address).toBe(address);
    }
  }
});
