import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { cp, mkdir } from "node:fs/promises";
import { createServer } from "node:net";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { expect, test } from "@playwright/test";

// Public documentation uses fresh anonymous sessions. Artifacts live outside docs/images.
const root = path.resolve(import.meta.dirname, "../../..");
const directory = path.join(root, "docs/media/public-en");
const apps = { web: "/en" };
test.use({
  locale: "en-US",
  colorScheme: "dark",
  reducedMotion: "reduce",
  video: "off",
  serviceWorkers: "block",
});

async function portNumber() {
  const listener = createServer();
  listener.listen(0, "127.0.0.1");
  await once(listener, "listening");
  const address = listener.address();
  listener.close();
  await once(listener, "close");
  if (typeof address !== "object" || !address) throw new Error("No loopback port available");
  return address.port;
}

for (const [name, route] of Object.entries(apps)) {
  test(`English Vaght public ${name} screens`, async ({ page }) => {
    const app = path.join(root, "apps", name);
    const output = path.join(app, ".next/standalone/apps", name);
    await mkdir(directory, { recursive: true });
    await cp(path.join(app, ".next/static"), path.join(output, ".next/static"), { recursive: true });
    await cp(path.join(app, "public"), path.join(output, "public"), {
      recursive: true,
    });
    const port = await portNumber();
    const url = `http://127.0.0.1:${port}`;
    const closed = "http://127.0.0.1:1";
    const server = spawn(process.execPath, [path.join(output, "server.js")], {
      cwd: app,
      stdio: "ignore",
      env: {
        PATH: process.env.PATH,
        HOSTNAME: "127.0.0.1",
        PORT: String(port),
        NODE_ENV: "production",
        NEXT_TELEMETRY_DISABLED: "1",
        APP_URL: url,
        WEB_URL: closed,
        API_INTERNAL_URL: closed,
        OIDC_ISSUER: closed,
        RESANA_CORE_URL: closed,
        SESSION_SECRET: randomBytes(32).toString("hex"),
      },
    });
    const stopped = once(server, "exit");
    try {
      await expect
        .poll(
          async () => {
            if (server.exitCode !== null) throw new Error("Documentation server stopped");
            return fetch(url + "/icon.svg", { redirect: "manual" }).then(
              (r) => r.status < 500,
              () => false,
            );
          },
          { timeout: 10000 },
        )
        .toBe(true);
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.name));
      await page.route("**/*", (request) => {
        const target = request.request();
        if (new URL(target.url()).origin !== url || !["GET", "HEAD"].includes(target.method())) {
          errors.push("unexpected request");
          return request.abort();
        }
        return request.continue();
      });
      await page.context().addCookies([{ name: "resana_theme", value: "dark", url }]);
      await page.setViewportSize({ width: 1440, height: 1000 });
      for (const screen of name === "web" ? [route, "/en/docs"] : [route]) {
        expect((await page.goto(url + screen))?.status()).toBe(200);
        await expect(page.locator("html")).toHaveAttribute("lang", "en");
        await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
        await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
        await expect(page.getByRole("heading").first()).toBeVisible();
        await page.evaluate(() => document.fonts.ready.then(() => true));
        await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        expect(await page.locator("body").innerText()).not.toMatch(/[\u0600-\u06ff]/u);
        const file = screen === route ? name : "guide";
        await page.screenshot({
          path: path.join(directory, file + ".png"),
          animations: "disabled",
        });
        expect(errors).toEqual([]);
      }
    } finally {
      if (server.exitCode === null && !server.signalCode) server.kill("SIGTERM");
      await Promise.race([stopped, delay(3000)]);
      if (server.exitCode === null && !server.signalCode) server.kill("SIGKILL");
      await stopped;
    }
  });
}
