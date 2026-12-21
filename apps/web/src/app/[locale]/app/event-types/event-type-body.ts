import { flag, int, text } from "@/lib/form";
import { isVideo } from "@/lib/meeting-locations";
import type { LocationOption, Question } from "@/lib/types";

const MINUTES: Record<string, number> = { minutes: 1, hours: 60, days: 1440 };

/** A value and its unit in minutes; nothing or nonsense keeps the default. */
function span(form: FormData, name: string, fallback: number): number {
  const value = int(form, `${name}_value`);
  return value === undefined ? fallback : value * (MINUTES[text(form, `${name}_unit`) ?? "minutes"] ?? 1);
}

function parsed<T>(form: FormData, name: string): T[] {
  const value: unknown = JSON.parse(text(form, name) ?? "[]");
  return Array.isArray(value) ? (value as T[]) : [];
}

/** What the meeting type form sends to the API, which checks every field again. */
export function eventTypeBody(form: FormData) {
  const durations = (text(form, "durations") ?? "30").split(",").map(Number);
  const kind = text(form, "location_kind") ?? "custom";
  const custom = !isVideo(kind) && kind !== "phone";
  return {
    slug: text(form, "slug"),
    title: text(form, "title"),
    description: text(form, "description") ?? null,
    status: text(form, "status") ?? "active",
    durations,
    slot_step_min: int(form, "slot_step_min") ?? 15,
    locations: [
      {
        kind,
        label: text(form, "location_label") ?? null,
        address: custom ? (text(form, "address") ?? null) : null,
        url: custom || kind === "teams" || kind === "zoom" ? (text(form, "url") ?? null) : null,
        map_url: custom ? (text(form, "map_url") ?? null) : null,
        phone_by: kind === "phone" ? (text(form, "phone_by") ?? "host") : null,
      },
      ...parsed<LocationOption>(form, "more_locations").map((place) => ({
        ...place,
        phone_by: place.kind === "phone" ? (place.phone_by ?? "host") : null,
      })),
    ],
    buffer_before: int(form, "buffer_before") ?? 0,
    buffer_after: int(form, "buffer_after") ?? 0,
    min_notice_min: span(form, "min_notice", 240),
    window_days: int(form, "window_days") ?? 60,
    daily_cap: int(form, "daily_cap") ?? null,
    weekly_cap: int(form, "weekly_cap") ?? null,
    questions: parsed<Question>(form, "questions").map((q) => ({
      id: q.id,
      label_fa: q.label_fa.trim(),
      label_en: q.label_en?.trim() || null,
      type: q.type,
      required: q.required,
      options: q.options,
    })),
    require_phone_otp: flag(form, "require_phone_otp"),
    requires_approval: flag(form, "requires_approval"),
    allow_agent_bookings: flag(form, "allow_agent_bookings"),
    self_service_cutoff_min: span(form, "cutoff", 120),
    ...(form.has("schedule_id") ? { schedule_id: text(form, "schedule_id") ?? null } : {}),
    stale_calendar_policy: text(form, "stale_calendar_policy") ?? null,
    host_note: text(form, "host_note") ?? null,
    privacy_note: text(form, "privacy_note") ?? null,
    contact_required: text(form, "contact_required") ?? "any",
  };
}
