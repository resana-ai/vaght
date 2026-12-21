import { ProductFigure } from "@/components/product-figure";
import { Card } from "@resana/ui/card";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { getMe } from "@/lib/session";
import type { CalendarList } from "@/lib/types";
import { get } from "@/lib/v";
import { CalendarRow, ConnectCard, Feeds, GoogleSetup } from "./calendars";

type Props = { params: Promise<{ locale: string }> };

export default async function CalendarsPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("calendars");
  const me = await getMe();
  const [{ items, google_reconnect }, providers, feeds] = await Promise.all([
    get<CalendarList>("/v1/calendars"),
    get<{ items: Parameters<typeof ConnectCard>[0]["providers"] }>("/v1/calendars/providers"),
    get<{ items: { id: string; created_at: string; last_read_at: string | null }[] }>("/v1/calendar-feeds"),
  ]);
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader title={t("title")} description={t("description")} />
        <ProductFigure panel links={["/app/bookings", "/app/availability"]} />
      </div>
      <div className="space-y-6">
        <GoogleSetup
          links={items}
          recovery={google_reconnect}
          enabled={providers.items.some((p) => p.provider === "google" && p.available)}
        />
        <Card id="calendar-links">
          <ul className="divide-y divide-line">
            {items.map((l) => (
              <CalendarRow
                key={l.id}
                link={l}
                locale={locale}
                zone={me?.host?.time_zone}
                testCalendar={Boolean(me?.providers.fake)}
              />
            ))}
          </ul>
        </Card>
        <ConnectCard
          providers={providers.items.filter((p) => p.provider !== "internal" && p.provider !== "google")}
          locale={locale === "en" ? "en" : "fa"}
        />
        <Feeds feeds={feeds.items} />
        <p className="text-sm text-muted">{t("privacy")}</p>
      </div>
    </>
  );
}
