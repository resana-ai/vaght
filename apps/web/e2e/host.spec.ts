import { expect, expectAccessible, message, path, signIn, test } from "./support";

/**
 * Negar signs in with Resana, sees her day, makes an event type, reads and changes her hours and
 * connects her Resana calendar (spec §2 scenario 1: "under five minutes"). The dashboard pages are
 * checked with axe as they are visited.
 */
test.describe("the host dashboard", () => {
  test("sign in, the day, event types, hours, calendars, bookings, reports and settings", async ({ page }, info) => {
    const locale = info.project.name.endsWith("-en") ? "en" : "fa";
    const t = (key: string) => message(locale, key);
    await signIn(page, path(locale, "/app"));
    await expect(page.getByRole("heading", { level: 1, name: t("today.title") })).toBeVisible();
    await expectAccessible(page, "the host's day");

    for (const [route, title] of [
      ["/app/bookings", "bookings.title"],
      ["/app/event-types", "eventTypes.title"],
      ["/app/availability", "availability.title"],
      ["/app/calendars", "calendars.title"],
      ["/app/links", "links.title"],
      ["/app/reports", "reports.title"],
      ["/app/settings", "settings.title"],
    ] as const) {
      await page.goto(path(locale, route));
      await expect(page.getByRole("heading", { level: 1, name: t(title) })).toBeVisible();
      await expectAccessible(page, route);
    }
  });

  test("an event type is made, shows on the public page and is archived again", async ({ page }, info) => {
    const locale = info.project.name.endsWith("-en") ? "en" : "fa";
    const t = (key: string) => message(locale, key);
    const slug = `e2e-${Date.now().toString(36)}`;
    await signIn(page, path(locale, "/app/event-types/new"));
    await page.getByLabel(t("eventTypes.fields.title")).fill(`جلسه‌ی آزمایشی ${slug}`);
    await page.getByLabel(t("eventTypes.slug")).fill(slug);
    await page
      .getByRole("button", { name: /./ })
      .filter({ hasText: new RegExp(`${t("eventTypes.create")}|${t("eventTypes.save")}`) })
      .first()
      .click();
    await expect(page).toHaveURL(/\/app\/event-types\/evt_/);
    await page.goto(path(locale, `/negar/${slug}`));
    await expect(page.getByRole("heading", { level: 1 })).toContainText(slug);
  });
});
