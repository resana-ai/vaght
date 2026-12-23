import "server-only";
import { type NextRequest, NextResponse } from "next/server";
import { OIDC_COOKIE } from "./constants";
import { loginLocale, safeReturnTo, seal, signInFailed, unseal } from "./oidc";

const name = OIDC_COOKIE + "_retry";
const path = "/api/auth/login";
const ttl = 300;

/** Keep the public error page cacheable without putting a private URL in its address. */
export async function failedLogin(returnTo?: string) {
  const location = signInFailed(returnTo);
  const response = NextResponse.redirect(location);
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("Cache-Control", "private, no-store");
  if (returnTo) {
    const resume = safeReturnTo(returnTo);
    const value = await seal({ resume, until: Date.now() + ttl * 1000 });
    response.cookies.set(name, value, {
      httpOnly: true,
      secure: location.protocol === "https:",
      sameSite: "lax",
      path,
      maxAge: ttl,
    });
  } else {
    response.cookies.delete({ name, path });
  }
  return response;
}

export function clearRetry(request: NextRequest, response: NextResponse) {
  if (request.cookies.has(name)) response.cookies.delete({ name, path });
}

/** Retry restores only the destination. The login handler always generates fresh state and PKCE. */
export async function loginDestination(request: NextRequest): Promise<string> {
  const query = request.nextUrl.searchParams;
  const locale = query.get("retry");
  if (query.has("returnTo") || (locale !== "en" && locale !== "fa")) {
    return safeReturnTo(query.get("returnTo"));
  }
  const saved = await unseal<{ resume: string; until: number }>(request.cookies.get(name)?.value).catch(() => null);
  const target = safeReturnTo(saved && saved.until > Date.now() ? saved.resume : null);
  if (loginLocale(target) === locale) return target;
  const bare = target.replace(/^\/(?:en|fa)(?=[/?#]|$)/, "");
  return safeReturnTo((locale === "en" ? "/en" : "") + (bare.startsWith("/") ? bare : "/" + bare));
}
