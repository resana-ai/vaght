import { ProductFigure } from "@/components/product-figure";
import { jalaliToIso, toJalali } from "@resana/ui/jalali";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { getMe } from "@/lib/session";
import type { EventType, Page, Schedule } from "@/lib/types";
import { get } from "@/lib/v";
import { Explain, NewPlan, NowruzSuggestion, Overrides, ScheduleEditor } from "./editors";

type Props = { params: Promise<{ locale: string }> };
const ZONES = [
  "Asia/Tehran",
  "Europe/Berlin",
  "Europe/London",
  "Europe/Istanbul",
  "Asia/Dubai",
  "America/Toronto",
  "America/New_York",
  "Australia/Sydney",
  "UTC",
];

export default async function AvailabilityPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("availability");
  const me = await getMe();
  const { items: schedules } = await get<{ items: Schedule[] }>("/v1/schedules");
  const { items: types } = await get<Page<EventType>>("/v1/event-types", { limit: 100, owner: "me" });
  const main = schedules.find((s) => s.is_default) ?? schedules[0];
  // in Esfand (the last Jalali month) the Nowruz closure of 1-13 Farvardin is suggested
  const today = new Date();
  const j = toJalali(today.getFullYear(), today.getMonth() + 1, today.getDate());
  const nowruz = j.jm === 12 ? jalaliToIso(j.jy + 1, 1, 1) : null;
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader title={t("title")} description={t("description")} />
        <ProductFigure panel links={["/app/calendars", "/app/bookings"]} />
      </div>
      <div className="space-y-6">
        {main && nowruz ? <NowruzSuggestion scheduleId={main.id} from={nowruz} /> : null}
        {schedules.map((s) => (
          <section key={s.id} className="space-y-4" aria-label={s.name}>
            <ScheduleEditor
              schedule={s}
              timeZones={Array.from(new Set([s.time_zone, me?.host?.time_zone ?? "Asia/Tehran", ...ZONES]))}
            />
            <Overrides schedule={s} />
          </section>
        ))}
        <NewPlan />
        <Explain eventTypes={types.map((e) => ({ id: e.id, title: e.title }))} tz={main?.time_zone ?? "Asia/Tehran"} />
      </div>
    </>
  );
}
