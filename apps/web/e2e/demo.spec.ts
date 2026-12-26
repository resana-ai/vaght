import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, message, path, signIn, test, USERNAME } from "./support";

/**
 * The README's pictures and the demo video: a guest from Berlin books Negar's page on a phone, and
 * Negar sees it on her day. Run on a stack with the demo person (`make media`); screenshots go to
 * docs/media/, the recording to test-results/videos (docs/make-gifs.sh makes the GIF).
 */
const MEDIA = join(import.meta.dirname, "..", "..", "..", "docs", "media");
mkdirSync(MEDIA, { recursive: true });

test.describe.configure({ mode: "serial" });

test("a guest books, the host sees it", async ({ browser }, info) => {
  const t = (key: string) => message("fa", key);
  const guest = await browser.newContext({
    viewport: { width: 420, height: 880 },
    deviceScaleFactor: 2,
    locale: "fa-IR",
    timezoneId: "Europe/Berlin",
    baseURL: info.project.use.baseURL,
    recordVideo: { dir: join(info.config.rootDir, "..", "test-results", "videos"), size: { width: 420, height: 880 } },
  });
  const page = await guest.newPage();
  await page.goto(path("fa", `/${USERNAME}`));
  await page.screenshot({ path: join(MEDIA, "screenshot-page.png") });
  await page
    .getByRole("link")
    .filter({ has: page.locator("h2, h3") })
    .first()
    .click();
  const day = page
    .locator("button[aria-label]:not([disabled])")
    .filter({ hasNot: page.locator("svg") })
    .nth(1);
  await day.click();
  await page
    .getByRole("button", { name: /^[۰-۹]{2}:[۰-۹]{2}/ })
    .first()
    .waitFor();
  await page.screenshot({ path: join(MEDIA, "screenshot-slots.png"), fullPage: true });
  await page
    .getByRole("button", { name: /^[۰-۹]{2}:[۰-۹]{2}/ })
    .nth(2)
    .click();
  await page.getByLabel(new RegExp(`^${t("book.name")}`)).fill("سامان احمدی");
  await page.getByLabel(new RegExp(`^${t("book.phone")}`)).fill("09351112233");
  await page.screenshot({ path: join(MEDIA, "screenshot-form.png"), fullPage: true });
  await page.getByRole("button", { name: t("book.confirm") }).click();
  await expect(page.getByText(t("book.booked"))).toBeVisible({ timeout: 20_000 });
  await page.screenshot({ path: join(MEDIA, "screenshot-confirmed.png"), fullPage: true });
  await guest.close();

  const host = await browser.newContext({
    viewport: { width: 1280, height: 820 },
    locale: "fa-IR",
    timezoneId: "Asia/Tehran",
    baseURL: info.project.use.baseURL,
  });
  const dashboard = await host.newPage();
  await signIn(dashboard, "/app");
  await expect(dashboard.getByRole("heading", { level: 1, name: t("today.title") })).toBeVisible();
  await dashboard.screenshot({ path: join(MEDIA, "screenshot-today.png") });
  for (const [route, name] of [
    ["/app/bookings", "screenshot-bookings"],
    ["/app/availability", "screenshot-availability"],
    ["/app/calendars", "screenshot-calendars"],
  ] as const) {
    await dashboard.goto(route);
    await dashboard.waitForLoadState("networkidle");
    await dashboard.screenshot({ path: join(MEDIA, `${name}.png`), fullPage: true });
  }
  await dashboard.emulateMedia({ colorScheme: "dark" });
  await dashboard.goto("/app");
  await dashboard.screenshot({ path: join(MEDIA, "screenshot-dark.png") });
  await host.close();
});
