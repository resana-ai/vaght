import { expect, expectAccessible, message, path, test, USERNAME } from "./support";

/**
 * A guest with no account books a host’s page from Berlin, sees the time in both zones, uses the
 * management link in the confirmation and cancels the booking (spec §2 scenario 1 and §3 "جابه‌جایی").
 */
test.describe("a guest books, manages and cancels", () => {
  test.use({ timezoneId: "Europe/Berlin" });

  test("the booking page, the three steps and the manage link", async ({ page }, info) => {
    const locale = info.project.name.endsWith("-en") ? "en" : "fa";
    const t = (key: string) => message(locale, key);
    await page.goto(path(locale, `/${USERNAME}`));
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expectAccessible(page, "the host's page");

    // step 1: the event type, a day and a time in the guest's own zone
    await page.locator(`main a[href$="/${USERNAME}/consult"]`).click();
    await expect(page.getByLabel(t("book.timeZone"), { exact: true })).toHaveValue("Europe/Berlin");
    const table = page.locator("main table").first();
    await expect(table).toHaveAttribute("aria-busy", "false");
    const days = table.locator("button:enabled");
    // A run close to a month boundary may have no working days left.
    if ((await days.count()) < 4) await page.getByRole("button", { name: t("book.nextMonth"), exact: true }).click();
    const day = days.nth(3);
    await day.click();
    await expect(day).toHaveAttribute("aria-pressed", "true");
    const time = page.getByRole("button", { name: /^[0-9۰-۹]{2}:[0-9۰-۹]{2}/ }).first();
    await expect(time).toBeVisible();
    await expectAccessible(page, "the day and time step");
    await time.click();

    // step 2: the form (name and one way to be reached)
    await page.locator('main input[name="name"]').fill("Arman Rezaei");
    await page.locator('main input[name="email"]').fill("visitor@resana.test");
    await expect(page.locator("main form bdi")).toHaveText(["Europe/Berlin", "Asia/Tehran"]); // both zones side by side
    await expectAccessible(page, "the form step");
    await page.getByRole("button", { name: t("book.confirm") }).click();

    // step 3: the confirmation, with the manage link
    await expect(page.getByText(t("book.booked"))).toBeVisible({ timeout: 20_000 });
    const manage = page.getByRole("link", { name: t("book.manage") });
    await expect(manage).toBeVisible();
    const href = (await manage.getAttribute("href")) as string;

    // the manage page: details, then cancel (no sign-in: the link is the key)
    await page.goto(href);
    await expect(page.getByText(t("manage.status.confirmed"), { exact: true }).first()).toBeVisible();
    await expectAccessible(page, "the manage page");
    await page
      .getByRole("button", { name: t("link.cancel") })
      .first()
      .click();
    await page.getByRole("combobox", { name: t("link.reason") }).selectOption("conflict");
    await page.getByRole("button", { name: t("link.cancelConfirm"), exact: true }).click();
    await expect(page.getByText(t("manage.status.cancelled"), { exact: true }).first()).toBeVisible();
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
