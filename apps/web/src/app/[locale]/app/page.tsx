import { IntegrationMark } from "@/components/integration-mark";
import { CopilotReview } from "@/components/copilot-review";
import { copilotContext } from "@/lib/copilot";
import { io } from "next/cache";
import { BellRing, CalendarDays, CalendarPlus, CalendarRange, Clock3, Eye, Globe, Link2, Unplug } from "lucide-react";
import { Link as BoardLink } from "@/i18n/navigation";
import { isoToJalali, todayIsoInTehran } from "@resana/ui/jalali";
import { ProductFigure } from "@/components/product-figure";
import { Alert } from "@resana/ui/alert";
import { Badge } from "@resana/ui/badge";
import { Button } from "@resana/ui/button";
import { Card } from "@resana/ui/card";
import { CopyButton } from "@resana/ui/copy-button";
import { EmptyState } from "@resana/ui/empty-state";
import { PageHeader } from "@resana/ui/page-header";
import { LoadingScreen } from "@resana/ui/loading";
import { SectionTitle } from "@resana/ui/section-title";
import { Stat } from "@resana/ui/stat";
import { redirect } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Suspense } from "react";
import { ActionButton } from "@/components/action-form";
import { Link } from "@/i18n/navigation";
import { BRAND_ID } from "@/lib/constants";
import { formatter } from "@/lib/format";
import { publicPreviewPath } from "@/lib/public-preview";
import { getMe } from "@/lib/session";
import type { CalendarLink, Notice } from "@/lib/types";
import { get } from "@/lib/v";
import { resolveNotice } from "./actions";

type Props = { params: Promise<{ locale: string }> };
interface Card_ {
  id: string;
  title: string;
  guest_name: string;
  start: string;
  end: string;
  status: string;
  location_kind: string;
  conflict: boolean;
  calendar_write: string;
}
interface Overview {
  today: Card_[];
  week: Card_[];
  notices: Notice[];
  calendars: CalendarLink[];
  page_url: string;
  time_zone: string;
}

export async function generateMetadata({ params }: Props) {
  const { locale } = await params;
  return { title: (await getTranslations({ locale, namespace: "today" }))("title") };
}

export default async function Today({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const common = await getTranslations("common");
  return (
    <Suspense fallback={<LoadingScreen label={common("loading")} />}>
      <HostOverview locale={locale} />
    </Suspense>
  );
}

async function HostOverview({ locale }: { locale: string }) {
  // Load the authenticated host and their current schedule only for this request.
  await io();
  const me = await getMe();
  if (!me?.host) redirect(locale === "en" ? "/en/app/onboarding" : "/app/onboarding");
  const t = await getTranslations("today");
  const f = formatter(locale, { cal: me?.host?.calendar_system, tz: me?.host?.time_zone });
  const o = await get<Overview>("/v1/host/overview");
  const pageUrl = `${me.public_url}${o.page_url}`;
  const down = o.calendars.filter((c) => c.status === "error" || c.status === "revoked").length;
  return (
    <>
      <div className="workspace-intro">
        <PageHeader
          title={t("title")}
          description={t("description")}
          actions={
            <>
              <CopyButton text={pageUrl} label={t("copyLink")} />
              <Button asChild variant="outline">
                <a href={publicPreviewPath(locale, o.page_url)} target="_blank" rel="noopener">
                  <Eye aria-hidden /> {t("viewPage")}
                </a>
              </Button>
            </>
          }
        />
        <ProductFigure panel />
      </div>
      <CopilotReview locale={locale} context={copilotContext(me.org_id, me.orgs)} />
      <nav className="board-actions" aria-label={locale === "fa" ? "دسترسی سریع" : "Quick actions"}>
        <BoardLink href="/app/event-types/new">
          <CalendarPlus aria-hidden />
          {locale === "fa" ? "جلسهٔ جدید" : "New event type"}
        </BoardLink>
        <BoardLink href="/app/availability">
          <Clock3 aria-hidden />
          {locale === "fa" ? "زمان آزاد" : "Availability"}
        </BoardLink>
        <BoardLink href="/app/links">
          <Link2 aria-hidden />
          {locale === "fa" ? "لینک‌ها" : "My links"}
        </BoardLink>
        <BoardLink href={"/holidays/" + isoToJalali(todayIsoInTehran()).jy}>
          <Globe aria-hidden />
          {locale === "fa" ? "تبدیل ساعت" : "Convert time"}
        </BoardLink>
      </nav>
      <div className="overview-strip">
        <Stat icon={<CalendarDays aria-hidden />} label={t("todayCount")} value={f.number(o.today.length)} />
        <Stat icon={<CalendarRange aria-hidden />} label={t("weekCount")} value={f.number(o.week.length)} />
        <Stat
          icon={<BellRing aria-hidden />}
          label={t("alerts")}
          value={f.number(o.notices.length)}
          hint={o.notices.length ? t("needsYou") : undefined}
        />
        <Stat
          icon={<Unplug aria-hidden />}
          label={t("calendarsDown")}
          value={f.number(down)}
          hint={down ? t("needsYou") : undefined}
        />
      </div>
      {o.notices.length ? (
        <section aria-label={t("alerts")} className="mb-6 space-y-2">
          {o.notices.map((n) => (
            <Alert
              key={n.id}
              tone={n.severity === "urgent" ? "danger" : "warning"}
              title={t(`notice.${n.kind}`, { count: Number(n.data.count ?? 0) })}
              action={
                <ActionButton size="sm" variant="outline" action={resolveNotice} fields={{ id: n.id }}>
                  {t("dismiss")}
                </ActionButton>
              }
            >
              {n.data.booking_id ? (
                <Link className="underline" href={`/app/bookings/${String(n.data.booking_id)}`}>
                  {t("open")}
                </Link>
              ) : null}
              {n.kind === "closure" ? (
                <>
                  {" "}
                  <Link className="underline" href="/app/bookings">
                    {t("review")}
                  </Link>
                </>
              ) : null}
              {n.kind.startsWith("calendar") ? (
                <>
                  {" "}
                  <Link className="underline" href="/app/calendars">
                    {t("fix")}
                  </Link>
                </>
              ) : null}
            </Alert>
          ))}
        </section>
      ) : null}
      <Card>
        <SectionTitle className="border-b border-line p-4 font-semibold">{t("thisWeek")}</SectionTitle>
        {o.week.length === 0 ? (
          <EmptyState product={BRAND_ID} locale={f.locale} compact title={t("empty")} description={t("emptyBody")} />
        ) : (
          <ul className="divide-y divide-line">
            {o.week.map((b) => (
              <li key={b.id}>
                <Link
                  href={`/app/bookings/${b.id}`}
                  className="flex flex-wrap items-center gap-3 p-4 hover:bg-surface-2"
                >
                  <span className="w-44 tabular-nums">{f.dateTime(b.start)}</span>
                  <span className="min-w-0 flex-1">
                    <span className="font-medium">{b.title}</span> · {b.guest_name}
                  </span>
                  {b.conflict ? <Badge tone="warning">{t("conflict")}</Badge> : null}
                  {b.calendar_write === "failed" ? <Badge tone="danger">{t("notWritten")}</Badge> : null}
                  <Badge tone="neutral">
                    <IntegrationMark provider={b.location_kind} size={14} />
                    {t(`location.${b.location_kind}`)}
                  </Badge>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
