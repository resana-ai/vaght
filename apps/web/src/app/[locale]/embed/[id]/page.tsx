import { notFound } from "next/navigation";
import { setRequestLocale } from "next-intl/server";
import { BookingFlow } from "@/components/booking-flow";
import { EmbedResizer } from "@/components/embed-resizer";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = { params: Promise<{ locale: string; id: string }> };
interface Embed {
  id: string;
  username: string;
  event_slug: string | null;
  hide_header: boolean;
}

/** The widget on a host's own site: the booking flow without the page around it. */
export default async function EmbedPage({ params }: Props) {
  const { locale, id } = await params;
  setRequestLocale(locale);
  const embed = await pub<Embed>(`embeds/${id}`);
  if (embed.status !== 200) notFound();
  const { username, event_slug } = embed.body;
  if (!event_slug) {
    const page = await pub<{ event_types: PublicEventType[] }>(`pages/${username}`);
    if (page.status !== 200 || page.body.event_types.length === 0) notFound();
    const first = page.body.event_types[0] as PublicEventType;
    return (
      <main className="p-3">
        <EmbedResizer id={id} />
        <BookingFlow eventType={first} lang={locale === "en" ? "en" : "fa"} embed />
      </main>
    );
  }
  const et = await pub<PublicEventType>(`pages/${username}/event-types/${event_slug}`);
  if (et.status !== 200) notFound();
  return (
    <main className="p-3">
      <EmbedResizer id={id} />
      <BookingFlow eventType={et.body} lang={locale === "en" ? "en" : "fa"} embed />
    </main>
  );
}
