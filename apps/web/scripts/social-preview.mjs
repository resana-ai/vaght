#!/usr/bin/env node
// Renders docs/media/social-preview.png (1280×640) for the GitHub "social preview" (handbook §19).
// Product icon from @resana/ui, Resana palette and self-hosted fonts; run by docs.yml.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "@playwright/test";

const PRODUCT = {
  id: "vaght",
  name: "Vaght",
  fa: "وقت",
  tagline: "Booking pages and meeting scheduling with a Jalali calendar",
  taglineFa: "نوبت‌دهی و جلسه با تقویم شمسی",
};

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const ui = join(root, "packages", "ui");
const require = createRequire(join(ui, "package.json"));
const fonts = ["@fontsource-variable/vazirmatn/index.css", "@fontsource-variable/sora/index.css"].map(
  (f) => pathToFileURL(require.resolve(f)).href,
);
let icon;
try {
  icon = readFileSync(join(ui, "brand", "products", PRODUCT.id, `${PRODUCT.id}-icon.svg`), "utf8");
} catch {
  icon = readFileSync(join(ui, "brand", "logo", "resana-icon.svg"), "utf8");
}

const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
${fonts.map((href) => `<link rel="stylesheet" href="${href}">`).join("")}
<style>
  body { margin: 0; width: 1280px; height: 640px; background: #0b1020; color: #f6f4ef; overflow: hidden;
         font-family: "Sora Variable", "Vazirmatn Variable", sans-serif; }
  .glow { position: absolute; inset: -40%; background: radial-gradient(closest-side at 30% 40%, #ff9a4d55, transparent 70%),
          radial-gradient(closest-side at 75% 65%, #38bdf855, transparent 70%), radial-gradient(closest-side at 55% 30%, #8b5cf640, transparent 70%); }
  .card { position: absolute; inset: 64px; display: flex; align-items: center; gap: 56px; }
  .icon svg { width: 240px; height: 240px; filter: drop-shadow(0 24px 60px #38bdf840); }
  h1 { font-size: 84px; margin: 0; letter-spacing: -0.02em; }
  .fa { font-family: "Vazirmatn Variable"; font-size: 52px; font-weight: 700; direction: rtl; margin-top: 8px; }
  p { font-size: 30px; margin: 20px 0 0; color: #c9cee0; }
  .bar { position: absolute; left: 0; right: 0; bottom: 0; height: 10px; background: linear-gradient(90deg, #ff9a4d, #ff5c47, #8b5cf6, #38bdf8); }
  .by { position: absolute; right: 64px; bottom: 40px; font-size: 22px; color: #9aa3b8; }
</style></head><body><div class="glow"></div>
<div class="card"><div class="icon">${icon}</div><div>
  <h1>${PRODUCT.name}</h1><div class="fa">${PRODUCT.fa}</div>
  <p>${PRODUCT.tagline}</p><p class="fa" style="font-size:30px;font-weight:500">${PRODUCT.taglineFa}</p>
</div></div><div class="by">resana.ai</div><div class="bar"></div></body></html>`;

const out = join(root, "docs", "media");
mkdirSync(out, { recursive: true });
const page_ = join(out, ".social-preview.html");
writeFileSync(page_, html);
const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
const page = await browser.newPage({ viewport: { width: 1280, height: 640 } });
await page.goto(pathToFileURL(page_).href);
await page.evaluate(() => document.fonts.ready);
await page.screenshot({ path: join(out, "social-preview.png") });
await browser.close();
const { rmSync } = await import("node:fs");
rmSync(page_);
console.log("docs/media/social-preview.png");
