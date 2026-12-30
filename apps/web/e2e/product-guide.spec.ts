import { expect, test } from "@playwright/test";

test("illustration, workflow and searchable product guide", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const scene = page.locator(".product-hero figure.iso-figure");
  const hotspots = scene.getByRole("button");
  await expect(hotspots).toHaveCount(3);
  await hotspots.first().hover();
  await expect(hotspots.first()).toHaveAttribute("data-near", "true");
  await hotspots.first().click();
  await expect(hotspots.first()).toHaveAttribute("aria-pressed", "true");
  await hotspots.last().focus();
  await page.keyboard.press("Enter");
  await expect(hotspots.last()).toHaveAttribute("aria-pressed", "true");
  await expect(hotspots.first()).toHaveAttribute("aria-pressed", "false");

  const second = page.locator(".product-guide details").nth(1);
  await second.locator("summary").click();
  await expect(second.locator("p")).toBeVisible();
  await page.locator(".feature-menu-trigger").first().click();
  await page.locator('[role="menuitem"][href$="/docs"]').click();
  await expect(page.locator("#topic-2")).toBeVisible();

  await page.keyboard.press("/");
  const query = page.locator(".guide-search input");
  await expect(query).toBeFocused();
  await query.fill(await page.locator("#topic-1").innerText());
  await query.press("Enter");
  await expect(page.locator("#topic-1")).toHaveAttribute("aria-pressed", "true");
  await query.press("Escape");
  await page.locator("#topic-2").click();
  await expect(page.locator("#topic-2")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#instructions a")).toHaveAttribute("href", /^\//);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("the resource map renders all three devices and opens localized references", async ({ page }, testInfo) => {
  const english = testInfo.project.name.endsWith("-en");
  const lang = english ? "en" : "fa";
  const prefix = english ? "/en" : "";
  for (const docs of [false, true]) {
    await page.goto(prefix + (docs ? "/docs" : "") || "/");
    const map = page.locator("#resource-map");
    await expect(map).toHaveCount(1);
    if (docs) {
      await page.locator('.guide-browser a[href="#resource-map"]').click();
      await expect(page).toHaveURL(/#resource-map$/);
    }
    await map.scrollIntoViewIfNeeded();
    await expect(map).toBeVisible();
    await expect(map).toHaveAttribute("dir", english ? "ltr" : "rtl");

    const sections = ["handbook", "workflows", "api"];
    for (const id of sections) {
      const href = "/reference/index.html?lang=" + lang + "&section=" + id;
      const item = map.locator('ol a[href="' + href + '"]');
      const pin = map.locator('.iso-pin[data-pin="' + id + '"]');
      await expect(item).toBeVisible();
      await expect(pin).toBeVisible();
      await expect(pin).toHaveAttribute("href", href);
      await expect(item).toHaveAccessibleName((await pin.getAttribute("aria-label")) ?? "");
      // A device is drawn as several solid faces with the same logical part id.
      await expect(map.locator('g.iso-piece[data-part="' + id + '"]:visible').first()).toBeVisible();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    const capture = docs ? "guide-map" : "landing-map";
    const path = testInfo.outputPath(capture + ".png");
    await map.screenshot({ path, animations: "disabled" });
    await testInfo.attach(capture, { contentType: "image/png", path });
    const section = docs ? "workflows" : english ? "api" : "handbook";
    if (docs) {
      await map.locator('.iso-pin[data-pin="workflows"]').click();
    } else {
      await map.locator('ol a[href$="section=' + section + '"]').press("Enter");
    }
    await expect(page).toHaveURL(
      (url) =>
        url.pathname === "/reference/index.html" &&
        url.searchParams.get("lang") === lang &&
        url.searchParams.get("section") === section,
    );
    await expect(page.locator("#title")).toBeVisible();
  }
});
