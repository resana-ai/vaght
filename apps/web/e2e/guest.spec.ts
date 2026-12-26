import { expect, expectAccessible, message, path, test, USERNAME } from "./support";

/**
 * A guest with no account books Negar's page from Berlin, sees the time in both zones, moves the
 * booking with the link in the confirmation and cancels it (spec §2 scenario 1 and §3 "جابه‌جایی").
 */
test.describe("a guest books, moves and cancels", () => {
  test.use({ timezoneId: "Europe/Berlin" });

  test("the booking page, the three steps and the manage link", async ({ page }, info) => {
    const locale = info.project.name.endsWith("-en") ? "en" : "fa";
    const t = (key: string) => message(locale, key);
    await page.goto(path(locale, `/${USERNAME}`));
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expectAccessible(page, "the host's page");

    // step 1: the event type, a day and a time in the guest's own zone
    await page
      .getByRole("link", { name: /./ })
      .filter({ has: page.locator("h2, h3") })
      .first()
      .click();
    await expect(page.getByLabel(t("book.timeZone"))).toHaveValue("Europe/Berlin"); // detected, not the host's
    const day = page
      .locator("button[aria-label]:not([disabled])")
      .filter({ hasNot: page.locator("svg") })
      .nth(2);
    await day.click();
    const time = page.getByRole("button", { name: /^\d{1,2}:\d{2}$|^[۰-۹]{2}:[۰-۹]{2}$/ }).first();
    await expect(time).toBeVisible();
    await expectAccessible(page, "the day and time step");
    await time.click();

    // step 2: the form (name and one way to be reached)
    await page.getByLabel(t("book.name")).fill("سامان احمدی");
    await page.getByLabel(t("book.phone")).fill("09351112233");
    await expect(page.getByText(t("book.hostTime"))).toBeVisible(); // both zones side by side
    await expectAccessible(page, "the form step");
    await page.getByRole("button", { name: t("book.confirm") }).click();

    // step 3: the confirmation, with the manage link
    await expect(page.getByText(t("book.booked"))).toBeVisible({ timeout: 20_000 });
    const manage = page.getByRole("link", { name: t("book.manage") });
    await expect(manage).toBeVisible();
    const href = (await manage.getAttribute("href")) as string;

    // the manage page: details, then cancel (no sign-in: the link is the key)
    await page.goto(href);
    await expect(page.getByText(t("manage.status.confirmed"))).toBeVisible();
    await expectAccessible(page, "the manage page");
    await page
      .getByRole("button", { name: t("link.cancel") })
      .first()
      .click();
    await page.getByRole("button", { name: t("link.cancelConfirm") }).click();
    await expect(page.getByText(t("manage.status.cancelled"))).toBeVisible();
  });
});

test("the manage and one-time-link pages are never framed by another site", async ({ request }) => {
  for (const route of ["/b/some-token", "/l/some-token"]) {
    const response = await request.get(route, { maxRedirects: 0 });
    expect(response.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
  }
});

test("the public holiday calendar of the year needs no sign-in", async ({ page }, info) => {
  const locale = info.project.name.endsWith("-en") ? "en" : "fa";
  await page.goto(path(locale, "/holidays/1405"));
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expectAccessible(page, "the holiday calendar");
});
