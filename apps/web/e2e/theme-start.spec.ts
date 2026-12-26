import { expect, test } from "@playwright/test";

// The first visible content must use the saved theme even when the app chunks
// are delayed. The inline bootstrap still runs when external JavaScript fails.
test("the saved theme is applied before the app starts", async ({ page, baseURL }) => {
  if (!baseURL) throw new Error("Configure the product base URL");
  const blocked = new Set<string>();
  await page.route("**/*", (route) => {
    const request = route.request();
    if (request.resourceType() === "script") {
      blocked.add(request.url());
      return route.abort("blockedbyclient");
    }
    return route.continue();
  });

  for (const [choice, operatingSystem, expected] of [
    ["light", "dark", "light"],
    ["system", "dark", "dark"],
    ["system", "light", "light"],
    ["dark", "light", "dark"],
  ] as const) {
    await page.emulateMedia({ colorScheme: operatingSystem });
    await page.context().addCookies([{ name: "resana_theme", value: choice, url: baseURL }]);
    await page.goto(expected === "light" ? "/en/docs" : "/docs", {
      waitUntil: "domcontentloaded",
    });
    await expect(page.locator("html")).toHaveAttribute("data-theme", expected);
    // A script imported from a client module in a custom <head> can suspend
    // while React is still binding the streamed document.
    const beforeContent = await page.evaluate(() => {
      const bootstrap = [...document.body.children].find(
        (node) => node.tagName === "SCRIPT" && node.textContent?.includes("resana_theme"),
      );
      if (!bootstrap) return false;
      for (let node = bootstrap.previousElementSibling; node; node = node.previousElementSibling) {
        if (node.getClientRects().length > 0) return false;
      }
      return true;
    });
    expect(beforeContent).toBe(true);
  }
  expect(blocked.size).toBeGreaterThan(0);
});
