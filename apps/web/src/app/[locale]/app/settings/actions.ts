"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { flag, idempotency, int, list, settle, text } from "@/lib/actions";
import { call, ifMatch } from "@/lib/v";

export async function saveProfile(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("settings");
  return settle(
    await call("PATCH", "/v1/host", {
      headers: ifMatch(int(form, "version") ?? 1),
      body: {
        display_name: text(form, "display_name"),
        headline: text(form, "headline") ?? null,
        time_zone: text(form, "time_zone"),
        locale: text(form, "locale"),
        calendar_system: text(form, "calendar_system"),
        email: text(form, "email") ?? null,
        phone: text(form, "phone") ?? null,
        status: text(form, "status"),
      },
    }),
    t("saved"),
  );
}

export async function changeUsername(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("settings");
  return settle(
    await call("POST", "/v1/host/username", { body: { username: text(form, "username") }, headers: idempotency(form) }),
    t("usernameChanged"),
  );
}

export async function saveSettings(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("settings");
  const offsets = (text(form, "reminders") ?? "1440,60")
    .split(/[,،\s]+/)
    .map((n) => Number(n) * 60)
    .filter((n) => n >= 10 && n <= 10080)
    .slice(0, 3);
  return settle(
    await call("PATCH", "/v1/host/settings", {
      headers: ifMatch(int(form, "version") ?? 1),
      body: {
        notify_channels: list(form, "notify_channels"),
        daily_digest_at: text(form, "daily_digest_at") ?? null,
        guest_as_attendee: flag(form, "guest_as_attendee"),
        stale_calendar_policy: text(form, "stale_calendar_policy") ?? "accept",
        max_open_bookings_per_phone: int(form, "max_open_bookings_per_phone") ?? 3,
        reminder_offsets: offsets.length ? offsets : [1440, 60],
        guest_retention_months: int(form, "guest_retention_months") ?? 12,
        max_per_day: int(form, "max_per_day") ?? null,
      },
    }),
    t("saved"),
  );
}

export async function createEmbed(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("settings");
  const origins = (text(form, "origins") ?? "").split(/[\s,]+/).filter(Boolean);
  return settle(
    await call("POST", "/v1/embeds", {
      body: {
        target: text(form, "event_type_id") ? "event_type" : "page",
        event_type_id: text(form, "event_type_id") ?? null,
        allowed_origins: origins,
        hide_header: flag(form, "hide_header"),
      },
      headers: idempotency(form),
    }),
    t("embedCreated"),
  );
}
