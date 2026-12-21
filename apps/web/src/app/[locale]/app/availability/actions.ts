"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { flag, idempotency, int, list, settle, text } from "@/lib/actions";
import { zonedToUtcIso } from "@/lib/tz";
import { call, ifMatch } from "@/lib/v";

const DAY_NAMES = ["sat", "sun", "mon", "tue", "wed", "thu", "fri"];

/** "09:00-12:00, 14:00-17:00" per weekday → the API's rules. A blank day is closed. */
function rulesOf(form: FormData) {
  const rules: { weekday: number; start: string; end: string }[] = [];
  DAY_NAMES.forEach((name, weekday) => {
    for (const range of (text(form, `day_${name}`) ?? "").split(/[,،]/)) {
      const match = /(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})/.exec(
        range.replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))),
      );
      if (match)
        rules.push({
          weekday,
          start: `${match[1]!.padStart(2, "0")}:${match[2]}`,
          end: `${match[3]!.padStart(2, "0")}:${match[4]}`,
        });
    }
  });
  return rules;
}

export async function saveSchedule(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("availability");
  const region = text(form, "region");
  return settle(
    await call("PATCH", `/v1/schedules/${text(form, "id")}`, {
      headers: ifMatch(int(form, "version") ?? 1),
      body: {
        name: text(form, "name"),
        time_zone: text(form, "time_zone"),
        rules: rulesOf(form),
        region: region === "none" ? null : region,
        respect_holidays: flag(form, "respect_holidays"),
        respect_sudden_closures: flag(form, "respect_sudden_closures"),
        closure_scopes: list(form, "closure_scopes").length ? list(form, "closure_scopes") : ["all"],
      },
    }),
    t("saved"),
  );
}

export async function addOverride(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("availability");
  const kind = text(form, "kind") ?? "closed";
  const intervals = (text(form, "intervals") ?? "").split(/[,،]/).flatMap((r) => {
    const m = /(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})/.exec(r);
    return m ? [{ start: `${m[1]!.padStart(2, "0")}:${m[2]}`, end: `${m[3]!.padStart(2, "0")}:${m[4]}` }] : [];
  });
  return settle(
    await call("PUT", `/v1/schedules/${text(form, "schedule_id")}/overrides/${text(form, "date")}`, {
      body: { kind, intervals, note: text(form, "note") ?? null },
    }),
    t("overrideSaved"),
  );
}

export async function removeOverride(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("availability");
  return settle(
    await call("DELETE", `/v1/schedules/${text(form, "schedule_id")}/overrides/${text(form, "date")}`),
    t("overrideRemoved"),
  );
}

/** The Nowruz suggestion: close 1–13 Farvardin in one click. */
export async function closeNowruz(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("availability");
  const from = text(form, "from") ?? "";
  const days = Array.from({ length: 13 }, (_, i) =>
    new Date(new Date(`${from}T00:00:00Z`).getTime() + i * 86400000).toISOString().slice(0, 10),
  );
  for (const day of days) {
    const r = await call("PUT", `/v1/schedules/${text(form, "schedule_id")}/overrides/${day}`, {
      body: { kind: "closed", intervals: [], note: "نوروز" },
    });
    if (!r.ok) return settle(r);
  }
  return settle(await call("GET", "/v1/schedules"), t("nowruzClosed"));
}

export async function explain(
  form: FormData,
): Promise<
  ActionResult<{ offered: boolean; reasons: { code: string; host_id?: string; calendar_link_id?: string }[] }>
> {
  const tz = text(form, "tz") ?? "Asia/Tehran";
  const start = zonedToUtcIso(text(form, "start") ?? "", tz);
  return settle(
    await call("GET", "/v1/availability/explain", { query: { event_type_id: text(form, "event_type_id"), start } }),
  );
}

export async function newSchedule(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("availability");
  const from = text(form, "active_from");
  const to = text(form, "active_to");
  return settle(
    await call("POST", "/v1/schedules", {
      headers: idempotency(form),
      body: {
        name: text(form, "name"),
        time_zone: text(form, "time_zone") ?? "Asia/Tehran",
        rules: [],
        active_from: from ?? null,
        active_to: to ?? null,
        region: text(form, "region") ?? null,
      },
    }),
    t("scheduleCreated"),
  );
}
