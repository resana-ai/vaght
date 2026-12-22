import { type NextRequest, NextResponse } from "next/server";
import { OIDC_COOKIE } from "@/lib/constants";
import { env } from "@/lib/env";
import { discover, loginLocale, pkceChallenge, publicUrl, randomToken, seal } from "@/lib/oidc";
import { clearRetry, failedLogin, loginDestination } from "@/lib/sign-in-retry";

export async function GET(request: NextRequest) {
  const { APP_URL, OIDC_CLIENT_ID, OIDC_SCOPES } = env();
  const state = randomToken();
  const verifier = randomToken(48);
  const returnTo = await loginDestination(request);
  const found = await discover().catch(() => undefined);
  if (!found) return failedLogin(returnTo);

  const authorize = new URL(publicUrl(found.authorization_endpoint));
  authorize.search = new URLSearchParams({
    response_type: "code",
    client_id: OIDC_CLIENT_ID,
    redirect_uri: `${APP_URL}/api/auth/callback`,
    scope: OIDC_SCOPES,
    ui_locales: loginLocale(returnTo),
    state,
    code_challenge: await pkceChallenge(verifier),
    code_challenge_method: "S256",
  }).toString();

  const response = NextResponse.redirect(authorize);
  clearRetry(request, response);
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("Cache-Control", "private, no-store");
  response.cookies.set(OIDC_COOKIE, await seal({ state, verifier, returnTo }), {
    httpOnly: true,
    secure: APP_URL.startsWith("https://"),
    sameSite: "lax",
    path: "/api/auth",
    maxAge: 600,
  });
  return response;
}
