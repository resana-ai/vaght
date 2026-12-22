import { ProductFigure } from "@/components/product-figure";
import { Alert } from "@resana/ui/alert";
import { Card } from "@resana/ui/card";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { Stat } from "@resana/ui/stat";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton } from "@/components/action-form";
import { Link } from "@/i18n/navigation";
import { formatter } from "@/lib/format";
import { getMe } from "@/lib/session";
import { ApiError, get } from "@/lib/v";
import { startExport } from "./actions";
import { type ReportQuery, reportPeriod } from "./period";

type Props = { params: Promise<{ locale: string }>; searchParams: Promise<ReportQuery> };
interface Overview {
  total: number;
  by_status: Record<string, number>;
  by_source: Record<string, number>;
  by_event_type: { event_type: string; total: number; confirmed?: number; cancelled?: number; no_show?: number }[];
  over_time: { period: string; total: number; cancelled?: number; no_show?: number }[];
  lead_time_hours: { median: number | null };
  conversion: number | null;
  cancellation_rate: number | null;
  no_show_rate: number | null;
  page_views: number;
}
interface Team {
  members: { host_id: string; display_name: string; bookings: number }[];
  heatmap: { weekday: number; hour: number; count: number }[];
  pools: {
    pool_id: string;
    total: number;
    members: { host_id: string; bookings: number; target: number; deviation: number }[];
  }[];
}
interface Reminders {
  channels: { channel: string; delivery_rate: number; sent?: number; fell_back?: number; failed?: number }[];
  fell_back: number;
  sms_sent: number;
}

export default async function ReportsPage({ params, searchParams }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("reports");
  const me = await getMe();
  const tz = me?.host?.time_zone ?? "Asia/Tehran";
  const { group, cal, days, from, to, until, fields } = reportPeriod(
    await searchParams,
    me?.host?.calendar_system ?? (locale === "fa" ? "jalali" : "gregorian"),
  );
  const f = formatter(locale, { cal, tz });
  const [o, r, upcoming] = await Promise.all([
    get<Overview>("/v1/reports/overview", fields),
    get<Reminders>("/v1/reports/reminders", { from, to }),
    get<Overview>("/v1/reports/overview", { ...fields, from: to, to: until }).catch((error: unknown) => {
      if (!(error instanceof ApiError)) throw error;
      return null;
    }),
  ]);
  let teamFailed = false;
  const team = me?.can_coordinate
    ? await get<Team>("/v1/reports/team", { from, to }).catch((error: unknown) => {
        if (!(error instanceof ApiError)) throw error; // a redirect to sign-in must pass
        teamFailed = error.status !== 402 && error.status !== 403; // those two: not part of the plan or role
        return null;
      })
    : null;
  const max = Math.max(1, ...o.over_time.map((p) => p.total));
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader
          title={t("title")}
          description={t("description")}
          actions={
            <ActionButton variant="outline" key={JSON.stringify(fields)} action={startExport} fields={fields}>
              {t("exportCsv")}
            </ActionButton>
          }
        />
        <ProductFigure panel links={["/app/bookings", "/app/event-types"]} />
      </div>
      <nav aria-label={t("range")} className="mb-2 flex flex-wrap gap-2 text-sm">
        {(["7", "30", "90"] as const).map((value) => (
          <Link
            key={value}
            href={{ pathname: "/app/reports", query: { group, cal, days: value } }}
            aria-current={days === value ? "true" : undefined}
            className={`rounded-control px-3 py-1.5 ${days === value ? "bg-surface-2 font-semibold" : "text-muted hover:bg-surface-2"}`}
          >
            {t("days", { days: f.number(Number(value)) })}
          </Link>
        ))}
      </nav>
      <nav aria-label={t("grouping")} className="mb-4 flex flex-wrap gap-2 text-sm">
        {(["day", "week", "month"] as const).map((g) => (
          <Link
            key={g}
            aria-current={group === g ? "true" : undefined}
            href={{ pathname: "/app/reports", query: { group: g, cal, days } }}
            className={`rounded-control px-3 py-1.5 ${group === g ? "bg-surface-2 font-semibold" : "text-muted hover:bg-surface-2"}`}
          >
            {t(`groups.${g}`)}
          </Link>
        ))}
        <span className="mx-2 text-line">|</span>
        {(["jalali", "gregorian"] as const).map((c) => (
          <Link
            key={c}
            aria-current={cal === c ? "true" : undefined}
            href={{ pathname: "/app/reports", query: { group, cal: c, days } }}
            className={`rounded-control px-3 py-1.5 ${cal === c ? "bg-surface-2 font-semibold" : "text-muted hover:bg-surface-2"}`}
          >
            {t(`cals.${c}`)}
          </Link>
        ))}
      </nav>
      <p className="mb-3 text-sm">
        <time dateTime={from}>{f.dateTime(from)}</time> – <time dateTime={to}>{f.dateTime(to)}</time>{" "}
        <bdi dir="ltr">({tz})</bdi> · {t("exclusive")}
      </p>
      <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label={t("total")} value={f.number(o.total)} />
        <Stat label={t("cancellationRate")} value={f.percent(o.cancellation_rate)} goodWhen="down" />
        <Stat label={t("noShowRate")} value={f.percent(o.no_show_rate)} goodWhen="down" />
        <Stat
          label={t("leadTime")}
          value={o.lead_time_hours.median == null ? "—" : f.number(Math.round(o.lead_time_hours.median))}
          unit={t("hours")}
        />
        <Stat label={t("conversion")} value={f.percent(o.conversion)} hint={t("views", { n: o.page_views })} />
      </div>
      <div className="mb-6 border-s-2 border-line ps-4 text-sm">
        {upcoming ? (
          <>
            <strong>{t("upcoming", { count: f.number(upcoming.by_status.confirmed ?? 0) })}</strong>{" "}
            <span className="text-muted">{t("until", { time: f.dateTime(until) })}</span>
          </>
        ) : (
          <Alert tone="warning">{t("upcomingFailed")}</Alert>
        )}
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("overTime")}</SectionTitle>
          {o.over_time.length === 0 ? <p className="text-sm text-muted">{t("empty")}</p> : null}
          <ul className="space-y-1.5 text-sm" aria-label={t("overTime")}>
            {o.over_time.map((p) => (
              <li key={p.period} className="flex items-center gap-3">
                <span className="w-24 shrink-0 tabular-nums text-muted" dir="ltr">
                  {f.digits(p.period)}
                </span>
                <span
                  className="h-3 rounded bg-accent"
                  style={{ width: `${Math.max(4, (p.total / max) * 100)}%` }}
                  aria-hidden
                />
                <span className="tabular-nums">{f.number(p.total)}</span>
              </li>
            ))}
          </ul>
        </Card>
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("byEventType")}</SectionTitle>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-start text-muted">
                <th className="py-1 text-start">{t("eventType")}</th>
                <th className="text-end">{t("total")}</th>
                <th className="text-end">{t("cancelled")}</th>
                <th className="text-end">{t("noShow")}</th>
              </tr>
            </thead>
            <tbody>
              {o.by_event_type.map((e) => (
                <tr key={e.event_type} className="border-t border-line">
                  <td className="py-1.5">{e.event_type}</td>
                  <td className="text-end tabular-nums">{f.number(e.total)}</td>
                  <td className="text-end tabular-nums">{f.number(e.cancelled ?? 0)}</td>
                  <td className="text-end tabular-nums">{f.number(e.no_show ?? 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <SectionTitle as="h3" className="mb-2 mt-5 text-sm font-semibold">
            {t("bySource")}
          </SectionTitle>
          <p className="flex flex-wrap gap-3 text-sm">
            {Object.entries(o.by_source).map(([k, v]) => (
              <span key={k}>
                {t(`sources.${k}`)}: <b className="tabular-nums">{f.number(v)}</b>
              </span>
            ))}
          </p>
        </Card>
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("reminders")}</SectionTitle>
          <ul className="space-y-1 text-sm">
            {r.channels.map((c) => (
              <li key={c.channel}>
                {t(`channels.${c.channel}`)}: <b className="tabular-nums">{f.percent(c.delivery_rate)}</b>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-sm text-muted">
            {t("fellBack", { n: r.fell_back })} · {t("smsUsed", { n: r.sms_sent })}
          </p>
        </Card>
        {teamFailed ? <Alert tone="warning">{t("teamFailed")}</Alert> : null}
        {team ? (
          <Card className="p-5">
            <SectionTitle className="mb-3 font-semibold">{t("teamLoad")}</SectionTitle>
            <ul className="space-y-1 text-sm">
              {team.members.map((m) => (
                <li key={m.host_id} className="flex justify-between">
                  <span>{m.display_name}</span>
                  <b className="tabular-nums">{f.number(m.bookings)}</b>
                </li>
              ))}
            </ul>
            {team.pools.map((p) => (
              <p key={p.pool_id} className="mt-3 text-sm text-muted">
                {t("fairness")}:{" "}
                {p.members.map((m) => `${f.number(m.bookings)}/${f.number(Math.round(m.target))}`).join(" · ")}
              </p>
            ))}
          </Card>
        ) : null}
      </div>
    </>
  );
}
