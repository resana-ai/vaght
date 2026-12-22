import { type NextRequest, NextResponse } from "next/server";
import { OIDC_COOKIE, ORG_COOKIE, REFRESH_COOKIE, RENEWALS_COOKIE, SESSION_COOKIE } from "@/lib/constants";
import { env } from "@/lib/env";
import { discover, publicUrl } from "@/lib/oidc";
import { forget } from "@/lib/renew";

/** Signing out never waits longer than this for Core. */
const PATIENCE_MS = 3000;

export async function POST(request: NextRequest) {
  const { APP_URL, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_ISSUER } = env();
  const refresh = request.cookies.get(REFRESH_COOKIE)?.value;
  if (refresh) await forget(refresh);
  const body = new URLSearchParams({
    token: refresh ?? "",
    token_type_hint: "refresh_token",
    client_id: OIDC_CLIENT_ID,
  });
  if (OIDC_CLIENT_SECRET) body.set("client_secret", OIDC_CLIENT_SECRET);
  const late = AbortSignal.timeout(PATIENCE_MS);
  const [found] = await Promise.all([
    Promise.race([
      discover().catch(() => undefined),
      new Promise<undefined>((resolve) => late.addEventListener("abort", () => resolve(undefined), { once: true })),
    ]),
    // end the whole rotation family at Core (RFC 7009); a failure or a silent Core never blocks signing out
    refresh &&
      fetch(`${OIDC_ISSUER}/oauth/revoke`, {
        method: "POST",
        body,
        cache: "no-store",
        signal: late,
      }).catch(() => undefined),
  ]);
  const target = found?.end_session_endpoint
    ? `${publicUrl(found.end_session_endpoint)}?post_logout_redirect_uri=${encodeURIComponent(APP_URL)}`
    : APP_URL;
  const response = NextResponse.redirect(target, { status: 303 });
  response.cookies.delete(SESSION_COOKIE);
  response.cookies.delete({ name: OIDC_COOKIE, path: "/api/auth" });
  response.cookies.delete({ name: RENEWALS_COOKIE, path: "/api/auth" });
  response.cookies.delete({ name: REFRESH_COOKIE, path: "/api/auth" });
  response.cookies.delete(ORG_COOKIE);
  return response;
}
