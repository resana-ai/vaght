import { type BrandId, PRODUCTS } from "@resana/ui/brand";

/** httpOnly cookie with the access token from "Sign in with Resana" (never readable by JS). Never
 * named like Core's own cookies (resana_session, resana_csrf, ...): cookies ignore ports. */
export const SESSION_COOKIE = "vaght_session";
/** The refresh token of that session (Core rotates it on use); lets a visit last past the 15-minute access token. */
export const REFRESH_COOKIE = "vaght_refresh";
/** How often the session was renewed in the last half minute (path /api/auth); stops a circle of redirects. */
export const RENEWALS_COOKIE = "vaght_renewals";
/** The active organisation, sent to the API as X-Resana-Org. */
export const ORG_COOKIE = "vaght_org";
/** Short-lived state of an OIDC login in flight (state, PKCE verifier, return path), signed. */
export const OIDC_COOKIE = "vaght_oidc";

export const PRODUCT = "vaght" as const;

/** The product's brand art id; the unrendered template falls back to the Resana mark. */
const KNOWN: readonly string[] = PRODUCTS.map((p) => p.id);
export const BRAND_ID = (KNOWN.includes(PRODUCT) ? PRODUCT : "resana") as BrandId;
