"use server";

import { toLatinDigits } from "@resana/ui/format";
import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { flag, idempotency, int, list, settle, text } from "@/lib/actions";
import { call, ifMatch } from "@/lib/v";
import { hostStart } from "../host-time";

const DAY_NAMES = ["sat", "sun", "mon", "tue", "wed", "thu", "fri"] as const;

/** Empty hours can close a whole day. Never discard an incomplete range. */
function parseHours(raw: string | undefined) {
  const intervals: { start: string; end: string }[] = [];
  if (!raw) return intervals;
  for (const range of toLatinDigits(raw).split(/[,،]/)) {
    const match = /^(\d{1,2}:[0-5]\d)\s*[-–—]\s*(\d{1,2}:[0-5]\d)$/.exec(range.trim());
    if (!match) return null;
    const start = match[1]!.padStart(5, "0");
    const end = match[2]!.padStart(5, "0");
    if (start >= end || end > "24:00") return null;
    intervals.push({ start, end });
  }
  return intervals;
}

function invalidHours(field: string, title: string): ActionResult {
  return { ok: false, error: { status: 422, title, fields: { [field]: title } } };
}

export async function saveSchedule(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("availability");
  const region = text(form, "region");
  const rules: { weekday: number; start: string; end: string }[] = [];
  for (const [weekday, name] of DAY_NAMES.entries()) {
    const field = `day_${name}`;
    const intervals = parseHours(text(form, field));
    if (!intervals) return invalidHours(field, t("badRanges", { field: t(`days.${name}`) }));
    for (const interval of intervals) rules.push({ weekday, ...interval });
  }
  return settle(
    await call("PATCH", `/v1/schedules/${text(form, "id")}`, {
      headers: ifMatch(int(form, "version") ?? 1),
      body: {
        name: text(form, "name"),
        time_zone: text(form, "time_zone"),
        rules,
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
  const intervals = parseHours(text(form, "intervals"));
  if (!intervals || (kind !== "closed" && !intervals.length)) {
    return invalidHours("intervals", t("badRanges", { field: t("overrideHours") }));
  }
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
  const parsed = await hostStart(form);
  if (!parsed.ok) return parsed;
  return settle(
    await call("GET", "/v1/availability/explain", {
      query: { event_type_id: text(form, "event_type_id"), start: parsed.start },
    }),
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
