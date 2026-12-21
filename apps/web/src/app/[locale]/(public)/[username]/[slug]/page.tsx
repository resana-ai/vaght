import { notFound } from "next/navigation";
import { setRequestLocale } from "next-intl/server";
import { BookingFlow } from "@/components/booking-flow";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = {
  params: Promise<{ locale: string; username: string; slug: string }>;
  searchParams: Promise<{ embed?: string }>;
};

async function load(username: string, slug: string): Promise<PublicEventType> {
  const res = await pub<PublicEventType>(
    `pages/${encodeURIComponent(username)}/event-types/${encodeURIComponent(slug)}`,
  );
  if (res.status !== 200) notFound();
  return res.body;
}

export async function generateMetadata({ params }: Props) {
  const { username, slug } = await params;
  const res = await pub<PublicEventType>(
    `pages/${encodeURIComponent(username)}/event-types/${encodeURIComponent(slug)}`,
  );
  if (res.status !== 200) return {};
  return {
    title: `${res.body.title} — ${res.body.host?.display_name ?? ""}`,
    description: res.body.description ?? undefined,
    robots: res.body.kind ? undefined : undefined,
  };
}

export default async function EventTypePage({ params, searchParams }: Props) {
  const { locale, username, slug } = await params;
  const { embed } = await searchParams;
  setRequestLocale(locale);
  const eventType = await load(username, slug);
  return <BookingFlow eventType={eventType} lang={locale === "en" ? "en" : "fa"} embed={embed === "1"} />;
}
