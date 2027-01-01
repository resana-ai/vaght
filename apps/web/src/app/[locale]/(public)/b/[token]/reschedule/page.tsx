import { notFound } from "next/navigation";
import { setRequestLocale } from "next-intl/server";
import { BookingFlow } from "@/components/booking-flow";
import { redirect } from "@/i18n/navigation";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = { params: Promise<{ locale: string; token: string }> };
export const metadata = { robots: { index: false, follow: false } };

export default async function ReschedulePage({ params }: Props) {
  const { locale, token } = await params;
  setRequestLocale(locale);
  const view = await pub<{
    event_type_id: string;
    event_type: { duration_min: number };
    guest_time_zone: string;
    guest_calendar: "gregorian" | "jalali";
    can_change: boolean;
    reschedules_left: number;
    proposal: { alternatives: string[] } | null;
    status: string;
  }>(`bookings/${token}`);
  if (view.status !== 200) notFound();
  if (!view.body.can_change || view.body.reschedules_left <= 0) {
    return redirect({ locale: locale === "en" ? "en" : "fa", href: `/b/${token}` });
  }
  const et = await pub<PublicEventType>(`event-types/${view.body.event_type_id}`);
  if (et.status !== 200) notFound();
  return (
    <BookingFlow
      eventType={{ ...et.body, durations: [view.body.event_type.duration_min] }}
      initialZone={view.body.guest_time_zone}
      initialCalendar={view.body.guest_calendar}
      lang={locale === "en" ? "en" : "fa"}
      mode="reschedule"
      manageToken={token}
      proposed={view.body.proposal?.alternatives ?? []}
    />
  );
}
