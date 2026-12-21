// Run only from the disposable integration harness. Never record session cookies.
import { chromium } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const [org, token, task, entity, manageToken, username] = JSON.parse(readFileSync(0, "utf8"));
const base = "http://127.0.0.1:3500";
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
  args: ["--disable-dev-shm-usage", "--disable-gpu"],
});
try {
  const page = await browser.newPage({
    viewport: task === "decline" ? { width: 390, height: 844 } : { width: 1440, height: 1000 },
    timezoneId: "Asia/Tehran",
  });
  await page.context().addCookies(
    [
      ["vaght_session", token],
      ["vaght_org", org],
    ].map(([name, value]) => ({
      url: base,
      name,
      value,
      httpOnly: true,
      sameSite: "Lax",
    })),
  );
  page.setDefaultTimeout(30000);
  const route = task === "edit" ? "event-types" : "bookings";
  const pageResponse = await page.goto(base + "/en/app/" + route + "/" + entity, {
    waitUntil: "domcontentloaded",
    timeout: 120000,
  });
  console.log("Loaded", task, pageResponse.status());
  if (pageResponse.status() !== 200) throw Error("Host page returned " + pageResponse.status());
  const button = (name) => page.getByRole("button", { name, exact: true });
  const capture = async (current = page, name = task) => {
    await current.evaluate(() => document.fonts.ready);
    if (process.env.SHOT_DIR)
      await current.screenshot({
        path: join(process.env.SHOT_DIR, "vaght-" + name + ".png"),
        fullPage: true,
      });
    if (await current.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1))
      throw Error("Document overflows");
  };
  if (task === "edit") {
    await page.locator("input[name=title]").fill("Support interview · revised");
    await page.getByText("I approve each booking", { exact: true }).click();
    await button("Add a question").click();
    await page
      .getByRole("textbox", { name: /Question text/ })
      .nth(1)
      .fill("زمان مناسب برای شروع");
    console.log("Ready to", task);
    await capture();
    await button("Save").click();
    await page.getByText("Saved", { exact: true }).first().waitFor();
    await page.reload({ waitUntil: "domcontentloaded" });
    await page
      .getByRole("heading", {
        name: "Support interview · revised",
        exact: true,
      })
      .first()
      .waitFor();
    if (
      (await page
        .getByRole("textbox", { name: /Question text/ })
        .nth(1)
        .inputValue()) !== "زمان مناسب برای شروع"
    ) {
      throw Error("The saved question was missing after reload");
    }
  } else {
    await button("Approve").waitFor();
    if (await button("Change host").count()) throw Error("Individual event offered team-only reassignment");
    if (await button("Attended").count()) throw Error("Attendance exposed before approval");
    // A separate browser context must see only the guest's view through the private link.
    const guest = await browser.newPage({
      viewport: { width: 390, height: 844 },
      timezoneId: "Asia/Tehran",
    });
    await guest.goto(base + "/en/b/" + encodeURIComponent(manageToken), {
      waitUntil: "domcontentloaded",
    });
    const calendar = guest.getByRole("link", {
      name: "Add to calendar",
      exact: true,
    });
    await guest.getByText("Awaiting approval", { exact: true }).waitFor();
    await guest
      .getByText("The time is held. We will tell you the host's answer.", {
        exact: true,
      })
      .waitFor();
    if (await calendar.count()) throw Error("Calendar offered before approval");
    await capture(guest, "guest-waiting");
    console.log("Ready to", task);
    await capture();
    if (task === "approve") await button("Approve").click();
    else {
      await button("Decline").click();
      await page.getByRole("alertdialog").getByRole("button", { name: "Decline", exact: true }).click();
    }
    // A modal can temporarily remove the background from the accessibility tree.
    // Wait for the new host status before reloading the independent guest view.
    const decision = task === "approve" ? "Confirmed" : "Cancelled";
    await page.getByText(decision, { exact: true }).first().waitFor();
    await button("Approve").waitFor({ state: "detached" });
    if (await button("Attended").count()) throw Error("Attendance exposed before start");
    await guest.reload({ waitUntil: "domcontentloaded" });
    await guest.getByText(decision, { exact: true }).first().waitFor();
    if (task === "approve") await calendar.waitFor();
    else if (await calendar.count()) throw Error("Cancelled booking still offers a calendar");
    await capture(guest, "guest-" + decision.toLowerCase());
    console.log("Chromium guest awaiting approval to", decision, "passed");
    if (task === "approve") {
      const href = await guest.getByRole("link", { name: "Reschedule", exact: true }).getAttribute("href");
      if (!href?.startsWith("/en/b/")) throw Error("Reschedule changed language");
    } else {
      await guest.goto(base + "/en/" + encodeURIComponent(username) + "/interview");
      await guest.getByText(/The host must approve this request/).waitFor();
      const day = guest.locator('table[aria-busy="false"] button:enabled').first();
      const next = guest.getByRole("button", {
        name: "Go to the next free day",
      });
      await day.or(next).first().waitFor();
      if (!(await day.count())) await next.click();
      else await day.click();
      await guest
        .getByRole("button", { name: /^\d\d?:\d\d/ })
        .first()
        .click();
      await guest.locator("input[name=name]").fill("Mobile guest");
      await guest.locator("input[name=phone]").fill("09351112234");
      await guest.locator("input[name=topic]").fill("Questions on scheduling");
      await guest.getByText(/The host must approve this request/).waitFor();
      await guest.getByRole("button", { name: "Request this time", exact: true }).click();
      await guest.getByText("Your request was sent", { exact: true }).waitFor();
      if (
        (await calendar.count()) ||
        (await guest.locator('a[href*="calendar.google.com"],a[href*="outlook.live.com"]').count())
      )
        throw Error("Request offered calendar shortcuts");
      await capture(guest, "guest-request");
      await guest.getByRole("link", { name: "Manage booking" }).click();
      await guest.getByText("Awaiting approval", { exact: true }).waitFor();
      console.log("Chromium mobile guest submitted an approval request and reopened it in English");
    }
  }
  console.log("Chromium host", task, "passed");
} finally {
  await browser.close();
}
