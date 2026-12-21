import { PageTitle } from "@resana/ui/page-art";
import { Card } from "@resana/ui/card";
import { EmptyState } from "@resana/ui/empty-state";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { BRAND_ID } from "@/lib/constants";
import { formatter } from "@/lib/format";
import { call, unwrap } from "@/lib/v";

type Props = { params: Promise<{ locale: string }> };
export const metadata = { robots: { index: false, follow: false } };

export default async function MyBookings({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("me");
  const f = formatter(locale);
  const { items } = unwrap(
    await call<{
      items: {
        id: string;
        status: string;
        start: string;
        event_type_title: string;
        host_display_name: string;
        display: { guest?: string };
      }[];
    }>("GET", "/v1/me/bookings"),
  );
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <PageTitle className="text-2xl font-bold" device="meeting">
        {t("title")}
      </PageTitle>
      {items.length === 0 ? (
        <Card>
          <EmptyState product={BRAND_ID} locale={f.locale} title={t("empty")} />
        </Card>
      ) : (
        <Card>
          <ul className="divide-y divide-line">
            {items.map((b) => (
              <li key={b.id} className="p-4">
                <p className="font-semibold">
                  {b.event_type_title} · {b.host_display_name}
                </p>
                <p className="text-sm text-muted">
                  {b.display.guest ?? f.dateTime(b.start)} · {t(`status.${b.status}`)}
                </p>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
