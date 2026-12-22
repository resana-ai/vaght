import { type NextRequest, NextResponse } from "next/server";
import { env } from "@/lib/env";

/**
 * The guest's door to the API. The booking page runs in a browser that never holds a token, so it
 * talks to this route, which forwards only the public paths (``/v1/public/*``) and adds what the
 * API needs to rate limit fairly: a cookie that identifies the device (CGNAT puts thousands of
 * phones behind one address, so the address alone cannot be the key).
 */
const DEVICE_COOKIE = "vaght_device";
const ALLOWED = /^(event-types|slot-reservations|otp|bookings|links|challenge|abuse-reports|pages|teams)(\/|$)/;
const FORWARD = ["content-type", "idempotency-key", "x-vaght-pow", "accept-language", "if-none-match"];

async function proxy(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  const joined = path.join("/");
  if (!ALLOWED.test(joined) || joined.includes("..")) return NextResponse.json({ code: "not_found" }, { status: 404 });
  const device = request.cookies.get(DEVICE_COOKIE)?.value ?? crypto.randomUUID().replaceAll("-", "");
  const url = new URL(`/v1/public/${joined}`, env().API_INTERNAL_URL);
  url.search = request.nextUrl.search;
  const headers = new Headers();
  for (const name of FORWARD) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set("x-vaght-device", device);
  const forwarded = request.headers.get("x-forwarded-for");
  if (forwarded) headers.set("x-forwarded-for", forwarded);
  const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.text();
  const upstream = await fetch(url, { method: request.method, headers, body, cache: "no-store", redirect: "manual" });
  const out = new NextResponse(upstream.status === 204 ? null : await upstream.arrayBuffer(), {
    status: upstream.status,
    headers: {
      "content-type": upstream.headers.get("content-type") ?? "application/json",
      "cache-control": "no-store",
      ...(upstream.headers.get("retry-after") ? { "retry-after": upstream.headers.get("retry-after") as string } : {}),
    },
  });
  if (!request.cookies.has(DEVICE_COOKIE)) {
    out.cookies.set(DEVICE_COOKIE, device, {
      httpOnly: true,
      sameSite: "lax",
      path: "/",
      maxAge: 365 * 86400,
      secure: env().APP_URL.startsWith("https://"),
    });
  }
  return out;
}

export { proxy as GET, proxy as POST, proxy as DELETE };
