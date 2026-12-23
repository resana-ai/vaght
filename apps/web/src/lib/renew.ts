import "server-only";
import { endRenewal, shareRenewal } from "./renewal";
import { env } from "./env";
import { readTokens } from "./oidc";

export interface Tokens {
  access_token: string;
  refresh_token?: string;
  expires_in?: number;
}

async function exchange(endpoint: string, refresh: string): Promise<Tokens | null> {
  const { OIDC_CLIENT_ID, OIDC_CLIENT_SECRET } = env();
  const body = new URLSearchParams({ grant_type: "refresh_token", refresh_token: refresh, client_id: OIDC_CLIENT_ID });
  if (OIDC_CLIENT_SECRET) body.set("client_secret", OIDC_CLIENT_SECRET);
  const answer = await fetch(endpoint, {
    method: "POST",
    body,
    cache: "no-store",
    signal: AbortSignal.timeout(10_000),
  });
  // Core is down or busy: the refresh token is still good, so this is no refusal.
  if (answer.status >= 500 || answer.status === 429) throw new Error(`Core answered ${answer.status}`);
  return answer.ok ? readTokens(answer) : null;
}

/** New tokens for a refresh token; null when Core refuses it; throws when Core cannot be asked. */
export function renew(endpoint: string, refresh: string): Promise<Tokens | null> {
  return shareRenewal(refresh, () => exchange(endpoint, refresh));
}

export function forget(refresh: string): Promise<void> {
  return endRenewal(refresh).catch(() => undefined);
}
