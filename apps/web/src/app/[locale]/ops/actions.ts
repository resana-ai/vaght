"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { idempotency, list, settle, text } from "@/lib/actions";
import { zonedToUtcIso } from "@/lib/tz";
import { call } from "@/lib/v";

/** Lines of «date title [kind]» → the days of a holiday set. */
function parseDays(raw: string) {
  return raw
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
    .map((line) => {
      const [date, ...rest] = line.split(/\s+/);
      const tentative = rest.includes("tentative");
      const lunar = rest.includes("lunar");
      const title = rest.filter((w) => w !== "tentative" && w !== "lunar").join(" ");
      return { date, title_fa: title, kind: lunar ? "lunar" : "official", tentative };
    });
}

export async function enterHolidaySet(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("ops");
  return settle(
    await call("POST", "/v1/ops/holiday-sets", {
      body: {
        region: text(form, "region") ?? "IR",
        year: Number(text(form, "year")),
        source: text(form, "source"),
        days: parseDays(text(form, "days") ?? ""),
      },
      headers: idempotency(form),
    }),
    t("entered"),
  );
}

export async function publishHolidaySet(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("ops");
  return settle(await call("POST", `/v1/ops/holiday-sets/${text(form, "id")}/publish`), t("published"));
}

export async function enterClosure(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("ops");
  const announced = text(form, "announced_at");
  return settle(
    await call("POST", "/v1/ops/sudden-closures", {
      body: {
        regions: (text(form, "regions") ?? "").split(/[\s,]+/).filter(Boolean),
        dates: (text(form, "dates") ?? "").split(/[\s,]+/).filter(Boolean),
        scopes: list(form, "scopes").length ? list(form, "scopes") : ["all"],
        cause: text(form, "cause") ?? "other",
        source_url: text(form, "source_url"),
        announced_at: announced ? zonedToUtcIso(announced, "Asia/Tehran") : new Date().toISOString(),
        title_fa: text(form, "title_fa") ?? null,
      },
      headers: idempotency(form),
    }),
    t("entered"),
  );
}

export async function publishClosure(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("ops");
  return settle(await call("POST", `/v1/ops/sudden-closures/${text(form, "id")}/publish`), t("published"));
}

export async function retractClosure(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("ops");
  return settle(await call("POST", `/v1/ops/sudden-closures/${text(form, "id")}/retract`), t("retracted"));
}

export async function decideAbuse(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("ops");
  return settle(
    await call("POST", `/v1/ops/abuse-reports/${text(form, "id")}/decisions`, {
      body: { decision: text(form, "decision") },
    }),
    t("decided"),
  );
}
