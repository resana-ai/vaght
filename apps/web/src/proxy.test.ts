// @vitest-environment node
import { NextRequest } from "next/server";
import { expect, it, vi } from "vitest";
import { SESSION_COOKIE } from "./lib/constants";

vi.mock("next-intl/middleware", () => ({ default: () => () => new Response(null, { status: 200 }) as never }));
vi.mock("./lib/keep-internal", () => ({ keepInternal: (response: Response) => response }));

import proxy from "./proxy";

const at = (path: string, cookie = "") =>
  proxy(new NextRequest(`http://site.test${path}`, { headers: cookie ? { cookie } : {} }));

it.each(["/app", "/en/app/bookings", "/me/bookings", "/ops"])(
  "asks the renewal route first, because a page never sees the refresh token: %s",
  async (path) => {
    const target = new URL((await at(`${path}?x=1`)).headers.get("location") ?? "");
    expect(target.pathname).toBe("/api/auth/refresh");
    expect(target.searchParams.get("returnTo")).toBe(`${path}?x=1`);
  },
);

it("lets public pages and a signed-in person through", async () => {
  expect((await at("/")).status).toBe(200);
  expect((await at("/app", `${SESSION_COOKIE}=t`)).status).toBe(200);
});
