import { EDITOR, expect, expectAccessible, message, path, signIn, test } from "./support";

/** Sign in and visit every host screen, then publish and retire an event type. */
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
    const editor = page.locator("form").filter({ has: page.locator('input[name="slug"]') });
    await editor.getByLabel(t("eventTypes.fields.title")).fill(`Portfolio review ${slug}`);
    await editor.locator('input[name="slug"]').fill(slug);
    await editor.getByRole("button", { name: t("eventTypes.create"), exact: true }).click();
    await expect(page).toHaveURL(/\/app\/event-types\/evt_/);
    const location = new URL(page.url());
    const details = path(locale, location.pathname.replace(/^\/en\//, "/"));
    try {
      await page.goto(path(locale, `/${EDITOR}/${slug}`));
      await expect(page.getByRole("heading", { level: 1 })).toContainText(slug);
    } finally {
      // Preserve the one-active-event Free limit between projects.
      await page.goto(details);
      await editor.locator("select[name=status]").selectOption("archived");
      await editor.getByRole("button", { name: t("eventTypes.save"), exact: true }).click();
      await expect(
        page.getByText(t("eventTypes.statuses.archived"), { exact: true }).filter({ visible: true }).first(),
      ).toBeVisible();
      await page.reload();
      await expect(editor.locator("select[name=status]")).toHaveValue("archived");
    }
  });
});
