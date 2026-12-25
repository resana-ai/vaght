// Records the Resana Copilot demo on a running stack: screenshots (2x) and a video of one real run
// (after tests/e2e/seed_demo.py).
//
//   node tests/e2e/demo_copilot.cjs <out-dir> [en|fa] [light|dark]
//
// It signs in through Keycloak like a person, waits for today's briefing, adds a ready-made
// automation, asks the copilot to open and publish an hourly role in Fori, approves the
// publication when the copilot stops for it, waits for the summary, and shows the settings with
// the per-tool rules. Everything is real: the model, the products and the approval.
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const [outDir = "docs/media", lang = "en", scheme = "light"] = process.argv.slice(2);
const CORE = process.env.RESANA_CORE_URL || "http://core.localhost:8080";
const EMAIL = process.env.RESANA_DEMO_EMAIL || "negar@diginow.example";
const PASSWORD = process.env.RESANA_DEMO_PASSWORD || "Resana-Demo-2026!";
const GOAL = {
  en: "Open 2 part-time warehouse packer roles at our Shahran fulfilment centre, paying 1,200,000,000 rials a month with insurance, and publish them on Fori.",
  fa: "دو موقعیت پاره‌وقت بسته‌بندی انبار در مرکز توزیع شهران باز کن، با حقوق ماهانه ۱٬۲۰۰٬۰۰۰٬۰۰۰ ریال و بیمه، و در فوری منتشرش کن.",
}[lang];
const name = (step) => path.join(outDir, `copilot-${step}-${lang}-${scheme}.png`);

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  const browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: { width: 1280, height: 860 },
    deviceScaleFactor: 2,
    colorScheme: scheme,
    locale: lang === "fa" ? "fa-IR" : "en-US",
    recordVideo: { dir: outDir, size: { width: 1280, height: 860 } },
  });
  const page = await context.newPage();
  await page.goto(`${CORE}/copilot?lang=${lang}`);
  const sso = page.locator("a[href*='/sso/start']").first();
  if (await sso.count()) await sso.click();
  await page.waitForURL(/sso\.localhost/, { timeout: 30000 });
  await page.screenshot({ path: path.join(outDir, `sso-signin-${lang}-${scheme}.png`) });
  await page.fill("#username", EMAIL);
  if (!(await page.locator("#password").count())) {
    await page.click("#kc-login");
    await page.waitForSelector("#password");
  }
  await page.fill("#password", PASSWORD);
  await page.click("#kc-login");
  await page.waitForURL(/\/copilot/, { timeout: 60000 });
  await page.waitForSelector("[data-briefing]:not([aria-busy])", { timeout: 120000 });
  await page.waitForTimeout(600);
  await page.screenshot({ path: name("welcome"), fullPage: true });

  const newAutomation = page.locator("[data-new-automation]");
  if (await newAutomation.count()) {
    await newAutomation.click();
    await page.locator("[data-recipe]").first().click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: name("automation") });
    const recipe = await page.locator("[data-automation-form] [name=name]").inputValue();
    const existing = await page.locator(".cp-autolist strong").allTextContents();
    if (existing.includes(recipe)) {
      await page.locator("[data-automation-form] button[value=cancel]").click();
    } else {
      await Promise.all([
        page.waitForNavigation({ waitUntil: "load" }),
        page.locator("[data-automation-form] button[value=save]").click(),
      ]);
      await page.waitForSelector("[data-briefing]:not([aria-busy])", { timeout: 120000 });
    }
  }

  await page.locator("#cp-goal").pressSequentially(GOAL, { delay: 12 });
  await page.click("[data-send]");
  const approve = page.locator(".cp-step.pending_approval .btn").first();
  await approve.waitFor({ timeout: 240000 });
  await page.waitForTimeout(600);
  await page.screenshot({ path: name("approval") });
  await approve.click();
  const answer = page.locator(".cp-msg.answer");
  for (let round = 0; round < 3; round += 1) {
    const next = page.locator(".cp-step.pending_approval .btn:not([disabled])").first();
    await Promise.race([answer.waitFor({ timeout: 240000 }), next.waitFor({ timeout: 240000 })]);
    if (await answer.count()) break;
    await next.click();
  }
  await answer.waitFor({ timeout: 240000 });
  await page.waitForTimeout(800);
  await page.screenshot({ path: name("done") });
  const settings = page.locator("[data-open-settings]");
  if (await settings.count()) {
    await settings.click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: name("settings") });
    const rules = page.locator(".cp-rules-set");
    await rules.scrollIntoViewIfNeeded();
    await page.locator(".cp-tools summary").filter({ hasText: /Fori|فوری/ }).first().click();
    await page.waitForTimeout(400);
    await page.locator(".cp-tools[open]").first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: name("rules") });
    await page.keyboard.press("Escape");
  }
  const video = page.video();
  await context.close();
  if (video) fs.renameSync(await video.path(), path.join(outDir, `copilot-demo-${lang}-${scheme}.webm`));
  await browser.close();
  console.log(`saved to ${outDir}`);
})().catch((error) => {
  console.error(error.stack || String(error));
  process.exit(1);
});
