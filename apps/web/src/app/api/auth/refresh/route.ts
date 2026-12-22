import { type NextRequest, NextResponse } from "next/server";
import { REFRESH_COOKIE, RENEWALS_COOKIE, SESSION_COOKIE } from "@/lib/constants";
import { env } from "@/lib/env";
import { discover, safeReturnTo } from "@/lib/oidc";
import { failedLogin } from "@/lib/sign-in-retry";
import { renew } from "@/lib/renew";

/** So many new sessions within half a minute mean that a page keeps refusing them: stop instead of going in a circle. */
const MOST_RENEWALS = 3;

/**
 * The access token lives fifteen minutes. A page that finds it gone sends the browser here, the only address that
 * sees the refresh token (cookie path /api/auth): swap it for a new pair (Core rotates it) and return to the page.
 * Without a usable refresh token the person signs in again.
 */
export async function GET(request: NextRequest) {
  const { APP_URL } = env();
  const returnTo = safeReturnTo(request.nextUrl.searchParams.get("returnTo"));
  const renewals = Number(request.cookies.get(RENEWALS_COOKIE)?.value) || 0;
  if (renewals >= MOST_RENEWALS) return failedLogin(returnTo);

  const signIn = new URL("/api/auth/login", APP_URL);
  signIn.searchParams.set("returnTo", returnTo);
  const refresh = request.cookies.get(REFRESH_COOKIE)?.value;
  if (!refresh) return NextResponse.redirect(signIn);

  const found = await discover().catch(() => undefined);
  if (!found) return failedLogin(returnTo);
  const tokens = await renew(found.token_endpoint, refresh).catch(() => undefined);
  if (tokens === undefined) return failedLogin(returnTo); // the refresh token stays for the next try
  if (!tokens) {
    const response = NextResponse.redirect(signIn);
    response.cookies.delete({ name: REFRESH_COOKIE, path: "/api/auth" });
    return response;
  }

  const base = { httpOnly: true, secure: APP_URL.startsWith("https://"), sameSite: "lax" } as const;
  const response = NextResponse.redirect(new URL(returnTo, APP_URL));
  response.cookies.set(SESSION_COOKIE, tokens.access_token, { ...base, path: "/", maxAge: tokens.expires_in ?? 900 });
  if (tokens.refresh_token)
    response.cookies.set(REFRESH_COOKIE, tokens.refresh_token, { ...base, path: "/api/auth", maxAge: 30 * 86400 });
  response.cookies.set(RENEWALS_COOKIE, String(renewals + 1), { ...base, path: "/api/auth", maxAge: 30 });
  return response;
}
