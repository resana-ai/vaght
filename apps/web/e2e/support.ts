import { readFileSync } from "node:fs";
import { join } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test as base } from "@playwright/test";

/** Disposable profiles are prepared through the development Core by `make e2e`. */
export const CORE = process.env.E2E_CORE ?? "http://localhost:8080";
export const USERNAME = process.env.E2E_USERNAME ?? "demo-host";
export const EDITOR = process.env.E2E_EDITOR ?? USERNAME;

type Messages = Record<string, unknown>;
const cache = new Map<string, Messages>();

/** The product's own message of a language, so a test reads what the page says in that language. */
export function message(locale: "fa" | "en", key: string): string {
  if (!cache.has(locale))
    cache.set(
      locale,
      JSON.parse(
        readFileSync(join(import.meta.dirname, "..", "src", "i18n", "messages", `${locale}.json`), "utf8"),
      ) as Messages,
    );
  const found = key
    .split(".")
    .reduce<unknown>((node, part) => (node as Messages | undefined)?.[part], cache.get(locale));
  if (typeof found !== "string") throw new Error(`no message ${locale}:${key}`);
  return found;
}

/** `/en/...` for English, bare paths for Persian (the default locale has no prefix). */
export function path(locale: "fa" | "en", route: string): string {
  return locale === "en" ? `/en${route}` : route;
}

/** "Sign in with Resana" through Core's own page, back to the web app. Reuses nothing: a fresh login. */
export async function signIn(page: Page, returnTo = "/app"): Promise<void> {
  const email = process.env.E2E_EMAIL;
  const password = process.env.E2E_PASSWORD;
  if (!email || !password || !email.endsWith("@resana.test")) throw new Error("Run make e2e with the local Core stack");
  await page.goto(`/api/auth/login?returnTo=${encodeURIComponent(returnTo)}`);
  await page.waitForURL((url) => url.pathname === "/signin" && url.origin === CORE);
  const login = page.locator('form[action="/signin"]');
  await login.locator("input[name=email]").fill(email);
  await login.locator("input[name=password]").fill(password);
  await login.locator("button[type=submit]").click();
  await page.waitForURL((url) => url.pathname === returnTo && url.origin !== CORE, { timeout: 30_000 });
}

/** WCAG 2.2 AA through axe-core: no violation of the A and AA rules on the page as it stands. */
export async function expectAccessible(page: Page, label: string): Promise<void> {
  // Read the rendered text once the page entrance has settled. Sampling a
  // partly transparent card can report inconsistent foreground contrast.
  await page.evaluate(async () => {
    await document.fonts.ready;
    const entrances = document
      .getAnimations()
      .filter(
        (animation) =>
          animation instanceof CSSAnimation &&
          animation.animationName === "rise-in" &&
          animation.playState === "running",
      );
    await Promise.allSettled(entrances.map((animation) => animation.finished));
  });
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const summary = results.violations.map(
    (v) =>
      `${v.id} (${v.impact}): ${v.nodes
        .slice(0, 3)
        .map((n) => n.target.join(" "))
        .join(", ")}`,
  );
  expect(summary, `axe violations on ${label}`).toEqual([]);
}

export const test = base.extend({});
export { expect };
