import { defineConfig, devices } from "@playwright/test";

/** E2E against the full compose stack (handbook §9.6). CHROME_PATH lets CI or a sandbox pin a browser. */
const launchOptions = process.env.CHROME_PATH
  ? { executablePath: process.env.CHROME_PATH, args: ["--no-sandbox"] }
  : {};

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: false, // one signed-in person and one shared stack: the specs share state
  workers: 1,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.E2E_DISPOSABLE ? [["list"]] : [["html", { open: "never" }], ["list"]],
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:3500",
    locale: "fa-IR",
    timezoneId: "Asia/Tehran",
    // Disposable sessions and booking links must not be saved in a trace.
    trace: process.env.E2E_DISPOSABLE ? "off" : "retain-on-failure",
    launchOptions,
  },
  projects: [
    { name: "desktop-fa", testIgnore: /demo\.spec\.ts/, use: { ...devices["Desktop Chrome"] } },
    { name: "mobile-fa", testIgnore: /demo\.spec\.ts/, use: { ...devices["Pixel 7"] } },
    { name: "desktop-en", testIgnore: /demo\.spec\.ts/, use: { ...devices["Desktop Chrome"], locale: "en-US" } },
    {
      name: "demo",
      testMatch: /demo\.spec\.ts/,
      use: { ...devices["Desktop Chrome"], video: { mode: "on", size: { width: 1280, height: 800 } } },
    },
  ],
});
