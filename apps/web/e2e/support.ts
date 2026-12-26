import { readFileSync } from "node:fs";
import { join } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test as base } from "@playwright/test";

/**
 * Helpers of the end-to-end suite. It runs against a stack with Resana Core v2 (sign-in), the
 * API and the web app up (`make e2e`, or the scripts of the shared stack), with the demo person
 * of the dev stack: `E2E_EMAIL` / `E2E_PASSWORD`, `E2E_CORE` (Core's origin).
 */
export const CORE = process.env.E2E_CORE ?? "http://core.localhost:8080";
export const EMAIL = process.env.E2E_EMAIL ?? "negar@diginow.example";
export const PASSWORD = process.env.E2E_PASSWORD ?? "Resana-Demo-2026!";
export const USERNAME = process.env.E2E_USERNAME ?? "negar";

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
  await page.goto(`/api/auth/login?returnTo=${encodeURIComponent(returnTo)}`);
  await page.waitForURL(/\/signin/);
  await page.locator("input[name=email]").fill(EMAIL);
  await page.locator("input[name=password]").fill(PASSWORD);
  await Promise.all([
    page.waitForURL((url) => !url.pathname.startsWith("/signin") && !url.pathname.startsWith("/oauth"), {
      timeout: 30_000,
    }),
    page.locator("button[type=submit]").click(),
  ]);
}

/** WCAG 2.2 AA through axe-core: no violation of the A and AA rules on the page as it stands. */
export async function expectAccessible(page: Page, label: string): Promise<void> {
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
