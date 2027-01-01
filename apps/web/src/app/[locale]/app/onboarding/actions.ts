"use server";

import { redirect } from "next/navigation";
import type { ActionResult } from "@/lib/action-result";
import { int, settle, text } from "@/lib/actions";
import { call } from "@/lib/v";

type Starter = { title_fa: string; title_en: string; durations: number[]; place: "custom" | "phone" };

const KINDS: Record<string, Starter> = {
  consult: {
    title_fa: "مشاوره",
    title_en: "Consultation",
    durations: [30],
    place: "custom",
  },
  intro: {
    title_fa: "آشنایی ۱۵ دقیقه‌ای",
    title_en: "15-minute intro",
    durations: [15],
    place: "phone",
  },
  interview: {
    title_fa: "مصاحبه‌ی فنی",
    title_en: "Technical interview",
    durations: [60],
    place: "custom",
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
  const location =
    kind.place === "phone"
      ? { kind: "phone", label: locale === "en" ? "Phone call" : "تماس تلفنی", phone_by: "host" }
      : { kind: "custom", label: locale === "en" ? "Meeting link" : "لینک جلسه" };
  const created = await call("POST", "/v1/event-types", {
    body: {
      slug: text(form, "slug") ?? "consult",
      title: locale === "fa" ? kind.title_fa : kind.title_en,
      durations: [int(form, "duration") ?? kind.durations[0]],
      locations: [location],
      buffer_after: 10,
      min_notice_min: 720,
    },
  });
  if (!created.ok && created.status !== 409) return settle(created);
  redirect(locale === "en" ? "/en/app" : "/app");
}
