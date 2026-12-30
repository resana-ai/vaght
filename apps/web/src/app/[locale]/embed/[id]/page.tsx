import { ArrowLeft, Clock } from "lucide-react";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { BookingFlow } from "@/components/booking-flow";
import { EmbedResizer } from "@/components/embed-resizer";
import { formatter } from "@/lib/format";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = {
  params: Promise<{ locale: string; id: string }>;
  searchParams: Promise<{ appointment?: string | string[] }>;
};
interface Embed {
  id: string;
  username: string;
  team_slug?: string;
  event_slug: string | null;
  hide_header: boolean;
}

/** The widget on a host's own site: the booking flow without the page around it. */
export default async function EmbedPage({ params, searchParams }: Props) {
  const { locale, id } = await params;
  setRequestLocale(locale);
  const embed = await pub<Embed>(`embeds/${id}`);
  if (embed.status !== 200) notFound();
  const { username, event_slug, team_slug } = embed.body;
  if (!event_slug) {
    const page = await pub<{ event_types: PublicEventType[] }>(`pages/${username}`);
    if (page.status !== 200 || page.body.event_types.length === 0) notFound();
    const { appointment } = await searchParams;
    const { event_types: choices } = page.body;
    const t = await getTranslations("host");
    if (choices.length > 1 && appointment === undefined) {
      const book = await getTranslations("book");
      const f = formatter(locale);
      return (
        <main className="space-y-3 p-3">
          <EmbedResizer id={id} />
          <h1 className="text-lg font-semibold">{t("chooseAppointment")}</h1>
          <ul className="space-y-2">
            {choices.map((event) => (
              <li key={event.id}>
                <a
                  href={`?appointment=${encodeURIComponent(event.id)}`}
                  className="flex min-h-12 flex-col gap-2 rounded-control border border-border p-3 hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-ring"
                >
                  <span className="font-semibold [overflow-wrap:anywhere]">{event.title}</span>
                  {event.description ? (
                    <span className="line-clamp-2 text-sm text-muted [overflow-wrap:anywhere]">
                      {event.description}
                    </span>
                  ) : null}
                  <span className="inline-flex flex-wrap items-center gap-1 text-sm text-muted">
                    <Clock aria-hidden className="size-4" />
                    {event.durations.map((d) => f.digits(d)).join("/")} {book("minutes")}
                  </span>
                </a>
              </li>
            ))}
          </ul>
        </main>
      );
    }
    // Only an appointment still published on this page can be selected.
    const chosen = appointment === undefined ? choices[0] : choices.find((event) => event.id === appointment);
    if (!chosen) notFound();
    return (
      <main className="p-3">
        <EmbedResizer id={id} />
        {choices.length > 1 ? (
          <a href="?" className="mb-2 inline-flex min-h-11 items-center gap-2 text-sm text-accent underline">
            <ArrowLeft className="size-4 rtl:rotate-180" aria-hidden />
            {t("otherAppointments")}
          </a>
        ) : null}
        <BookingFlow key={chosen.id} eventType={chosen} lang={locale === "en" ? "en" : "fa"} embed />
      </main>
    );
  }
  const owner = team_slug ? `teams/${team_slug}` : `pages/${username}`;
  const et = await pub<PublicEventType>(`${owner}/event-types/${event_slug}`);
  if (et.status !== 200) notFound();
  return (
    <main className="p-3">
      <EmbedResizer id={id} />
      <BookingFlow eventType={et.body} lang={locale === "en" ? "en" : "fa"} embed />
    </main>
  );
}
