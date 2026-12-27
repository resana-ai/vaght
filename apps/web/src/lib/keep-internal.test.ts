import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";
import { describe, expect, it } from "vitest";
import { keepInternal } from "./keep-internal";

function request(url: string, origin: string) {
  return { url, nextUrl: { origin } } as unknown as NextRequest;
}

describe("next-intl rewrites stay on the server's own origin", () => {
  it("rewrites to the origin the server listens on", () => {
    const response = NextResponse.next();
    response.headers.set("x-middleware-rewrite", "http://vaght.localhost:3500/fa/negar?x=1");
    const out = keepInternal(response, request("http://vaght.localhost:3500/negar", "http://0.0.0.0:3500"));
    expect(out.headers.get("x-middleware-rewrite")).toBe("http://0.0.0.0:3500/fa/negar?x=1");
  });

  it("leaves a rewrite to another host alone", () => {
    const response = NextResponse.next();
    response.headers.set("x-middleware-rewrite", "http://other.example/x");
    const out = keepInternal(response, request("http://vaght.localhost:3500/x", "http://0.0.0.0:3500"));
    expect(out.headers.get("x-middleware-rewrite")).toBe("http://other.example/x");
  });

  it("does nothing without a rewrite", () => {
    const out = keepInternal(NextResponse.next(), request("http://a.test/", "http://0.0.0.0:3500"));
    expect(out.headers.get("x-middleware-rewrite")).toBeNull();
  });
});
