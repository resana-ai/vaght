// Sign in through the whole chain a person sees: product -> Resana Core -> Keycloak -> Core ->
// product callback. Prints the product's token response as JSON on stdout.
//
//   node sso_login.cjs <client_id> <client_secret> <redirect_uri> "<scopes>" <email> <password>
//
// The product web app is not needed: the browser's navigation to the redirect URI is intercepted
// and the authorization code is exchanged here, exactly as the app's /api/auth/callback would.
const crypto = require("node:crypto");
const { chromium } = require("playwright");

const [clientId, clientSecret, redirectUri, scopes, email, password] = process.argv.slice(2);
const CORE = process.env.RESANA_CORE_URL || "http://core.localhost:8080";
const b64url = (buf) => buf.toString("base64url");

(async () => {
  const verifier = b64url(crypto.randomBytes(32));
  const challenge = b64url(crypto.createHash("sha256").update(verifier).digest());
  const state = b64url(crypto.randomBytes(16));
  const authorize = new URL(`${CORE}/oauth/authorize`);
  Object.entries({
    response_type: "code",
    client_id: clientId,
    redirect_uri: redirectUri,
    scope: scopes,
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
    ui_locales: "en",
  }).forEach(([k, v]) => authorize.searchParams.set(k, v));

  const browser = await chromium.launch();
  const page = await browser.newPage();
  let code = null;
  // Core answers the authorization with a 303 to the product callback; Playwright does not route
  // redirected requests, so the code is read from the request itself (nothing listens there).
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.origin + url.pathname === redirectUri && url.searchParams.get("state") === state) {
      code = url.searchParams.get("code");
    }
  });

  await page.goto(authorize.toString());
  // Core's sign-in page offers the organisation's SSO; Keycloak shows the Resana login theme.
  const sso = page.locator("a[href*='/sso/start'], button:has-text('SSO'), a:has-text('SSO')").first();
  if (await sso.count()) await sso.click();
  await page.waitForURL(/sso\.localhost/, { timeout: 30000 });
  await page.fill("#username", email);
  // With Organizations on, Keycloak asks for the email first (identity-first login) and then for
  // the password; without them both fields are on one page.
  if (!(await page.locator("#password").count())) {
    await page.click("#kc-login");
    await page.waitForSelector("#password", { timeout: 30000 });
  }
  await page.fill("#password", password);
  await page.click("#kc-login");
  // A consent screen appears for third-party clients only; first-party apps go straight through.
  const allow = page.locator("button[name='decision'][value='allow'], button:has-text('Allow')");
  for (let i = 0; i < 20 && !code; i++) {
    if (await allow.count()) await allow.first().click();
    await page.waitForTimeout(500);
  }
  if (!code) {
    const text = (await page.locator("body").innerText().catch(() => "")).slice(0, 600);
    await browser.close();
    throw new Error(`no authorization code reached the product callback; stopped at ${page.url()}: ${text}`);
  }
  await browser.close();

  const body = new URLSearchParams({
    grant_type: "authorization_code",
    code,
    redirect_uri: redirectUri,
    client_id: clientId,
    client_secret: clientSecret,
    code_verifier: verifier,
  });
  const res = await fetch(`${CORE}/oauth/token`, { method: "POST", body });
  const tokens = await res.json();
  if (!res.ok) throw new Error(`token exchange failed: ${res.status} ${JSON.stringify(tokens)}`);
  process.stdout.write(JSON.stringify(tokens));
})().catch((err) => {
  console.error(err.stack || String(err));
  process.exit(1);
});
