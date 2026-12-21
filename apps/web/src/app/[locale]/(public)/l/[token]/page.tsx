import { Alert } from "@resana/ui/alert";
import { setRequestLocale, getTranslations } from "next-intl/server";
import { BookingFlow } from "@/components/booking-flow";
import { NoneFits } from "@/components/manage-actions";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = { params: Promise<{ locale: string; token: string }> };
export const metadata = { robots: { index: false, follow: false } };

interface LinkPage {
  event_type: PublicEventType;
  expires_at: string;
  prefill: { name: string | null };
  holds: { id: string; start: string; end: string }[];
}

/** A candidate's one-time link: the held times first, the panel's other free times below. */
export default async function LinkPage({ params }: Props) {
  const { locale, token } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("link");
  const res = await pub<LinkPage>(`links/${token}`);
  if (res.status !== 200) {
    return (
      <div className="mx-auto max-w-xl">
        <Alert tone="warning" title={t("unavailable")}>
          {t("unavailableBody")}
        </Alert>
      </div>
    );
  }
  return (
    <div className="space-y-6">
      <BookingFlow
        eventType={res.body.event_type}
        lang={locale === "en" ? "en" : "fa"}
        linkToken={token}
        prefillName={res.body.prefill.name ?? undefined}
        holds={res.body.holds}
      />
      <NoneFits token={token} />
    </div>
  );
}
