"use client";

import { ArrowUpRight, Sparkles } from "lucide-react";
import { useState } from "react";
import type { copilotContext } from "@/lib/copilot";

type Context = ReturnType<typeof copilotContext>;
type Lang = "en" | "fa";

export const playbooks = [
  {
    id: "vaght_calendar",
    en: "Review my hosted meetings",
    fa: "مرور قرارهای من به‌عنوان میزبان",
    steps: [{ en: "Vaght · Hosted meetings", fa: "وقت · قرارهای میزبانی" }],
  },
  {
    id: "interview_kit",
    en: "Plan an interview round",
    fa: "برنامه‌ریزی یک دور مصاحبه",
    steps: [
      { en: "Vaght · Hosted meetings", fa: "وقت · قرارهای میزبانی" },
      { en: "Sohbat · Open interviews", fa: "صحبت · مصاحبه‌های باز" },
      { en: "Tavan · Active assessments", fa: "توان · آزمون‌های فعال" },
    ],
  },
  {
    id: "pipeline_insights",
    en: "Explain hiring activity",
    fa: "تحلیل روند جذب",
    steps: [
      { en: "Resana · Applications at each stage", fa: "رسانا · تعداد درخواست‌ها در هر مرحله" },
      { en: "AI · Summary and next step", fa: "هوش مصنوعی · خلاصه و گام بعد" },
    ],
  },
] as const;

export function reviewUrl(context: NonNullable<Context>, lang: Lang, plan: (typeof playbooks)[number], days = "30") {
  const url = new URL(context.url);
  url.search = new URLSearchParams({ org: context.org, lang, playbook: plan.id }).toString();
  if (plan.id === "pipeline_insights" && ["7", "30", "90"].includes(days)) url.searchParams.set("days", days);

  return url.href;
}

/** Selection only prepares a link. The user reviews inputs and starts the run inside Core. */
export function CopilotReview({ context, locale }: { context: Context; locale: string }) {
  const [selected, setSelected] = useState<string>(playbooks[0].id);
  const [days, setDays] = useState("30");
  if (!context) return null;
  const lang = locale === "fa" ? "fa" : "en";
  const fa = lang === "fa";
  const plan = playbooks.find((item) => item.id === selected) ?? playbooks[0];
  const pipeline = plan.id === "pipeline_insights";
  return (
    <section aria-label={fa ? "دستیار رسانا" : "Resana assistant"} className="copilot-review">
      <div className="review-controls">
        <strong>
          <Sparkles aria-hidden />
          {fa ? "دستیار رسانا" : "Resana assistant"}
        </strong>
        <select
          aria-label={fa ? "انتخاب کار" : "Choose a task"}
          value={plan.id}
          onChange={(event) => setSelected(event.target.value)}
        >
          {playbooks.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry[lang]}
            </option>
          ))}
        </select>
        {pipeline && (
          <select
            aria-label={fa ? "بازهٔ زمانی" : "Review period"}
            value={days}
            onChange={(event) => setDays(event.target.value)}
          >
            {[7, 30, 90].map((n) => (
              <option value={n} key={n}>
                {fa ? n.toLocaleString("fa-IR") + " روز اخیر" : "Last " + n + " days"}
              </option>
            ))}
          </select>
        )}
        <a href={reviewUrl(context, lang, plan, days)} target="_blank" rel="noopener noreferrer">
          {fa ? "ادامه در رسانا" : "Continue in Resana"}
          <ArrowUpRight aria-hidden />
        </a>
      </div>
      <div aria-live="polite" aria-atomic="true" className="review-details">
        <ol>
          {plan.steps.map((step, i) => (
            <li key={step.en}>
              <b>{(i + 1).toLocaleString(fa ? "fa-IR" : "en")}</b>
              {step[lang]}
            </li>
          ))}
        </ol>
        <span>{fa ? "فقط با تأیید شما در رسانا شروع می‌شود" : "Starts only when you confirm in Resana."}</span>
      </div>
    </section>
  );
}
