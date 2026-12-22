"use server";

import { redirect } from "next/navigation";
import type { ActionResult } from "@/lib/action-result";
import { int, settle, text } from "@/lib/actions";
import { call } from "@/lib/v";

const KINDS: Record<string, { title_fa: string; title_en: string; durations: number[]; locations: object[] }> = {
  consult: {
    title_fa: "مشاوره",
    title_en: "Consultation",
    durations: [30],
    locations: [{ kind: "custom", label: "لینک جلسه" }],
  },
  intro: {
    title_fa: "آشنایی ۱۵ دقیقه‌ای",
    title_en: "15-minute intro",
    durations: [15],
    locations: [{ kind: "phone", label: "تماس تلفنی", phone_by: "host" }],
  },
  interview: {
    title_fa: "مصاحبه‌ی فنی",
    title_en: "Technical interview",
    durations: [60],
    locations: [{ kind: "custom", label: "لینک جلسه" }],
  },
};

/** Step 1-2 of onboarding: the page and its first event type, in one go. */
export async function createPage(form: FormData): Promise<ActionResult> {
  const locale = text(form, "locale") === "en" ? "en" : "fa";
  const tz = text(form, "time_zone") ?? "Asia/Tehran";
  const host = await call("POST", "/v1/host", {
    body: {
      username: text(form, "username"),
      display_name: text(form, "display_name"),
      time_zone: tz,
      locale,
      headline: text(form, "headline") ?? null,
    },
  });
  if (!host.ok && host.status !== 409) return settle(host);
  const kind = KINDS[text(form, "kind") ?? "consult"] ?? KINDS.consult!;
  const created = await call("POST", "/v1/event-types", {
    body: {
      slug: text(form, "slug") ?? "consult",
      title: locale === "fa" ? kind.title_fa : kind.title_en,
      durations: [int(form, "duration") ?? kind.durations[0]],
      locations: kind.locations,
      buffer_after: 10,
      min_notice_min: 720,
    },
  });
  if (!created.ok && created.status !== 409) return settle(created);
  redirect("/app");
}
