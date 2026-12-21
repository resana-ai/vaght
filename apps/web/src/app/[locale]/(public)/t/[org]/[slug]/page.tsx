import { notFound } from "next/navigation";
import { setRequestLocale } from "next-intl/server";
import { BookingFlow } from "@/components/booking-flow";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = { params: Promise<{ locale: string; org: string; slug: string }> };

export default async function TeamEventTypePage({ params }: Props) {
  const { locale, org, slug } = await params;
  setRequestLocale(locale);
  const res = await pub<PublicEventType>(`teams/${encodeURIComponent(org)}/event-types/${encodeURIComponent(slug)}`);
  if (res.status !== 200) notFound();
  return <BookingFlow eventType={res.body} lang={locale === "en" ? "en" : "fa"} />;
}
