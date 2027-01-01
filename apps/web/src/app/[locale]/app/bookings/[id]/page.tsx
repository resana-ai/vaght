import { RoomAccess } from "@/components/room-access";
import { MeetAccess } from "@/components/meet-access";
import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { crumbLink } from "@/components/app-link";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { formatter } from "@/lib/format";
import { getMe } from "@/lib/session";
import type { Booking } from "@/lib/types";
import { get } from "@/lib/v";
import { BookingActions } from "./booking-actions";

type Props = { params: Promise<{ locale: string; id: string }> };

export default async function BookingPage({ params }: Props) {
  const { locale, id } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("bookings");
  const source = await getTranslations("reports.sources");
  const me = await getMe();
  const f = formatter(locale, { cal: me?.host?.calendar_system, tz: me?.host?.time_zone });
  const b = await get<Booking>(`/v1/bookings/${id}`);
  const active = b.status === "confirmed" || b.status === "pending_approval";
  const label = (id: string) => {
    const asked = b.questions?.find((q) => q.id === id);
    return asked ? (locale === "en" && asked.label_en) || asked.label_fa : t("oldQuestion");
  };
  return (
    <>
      <PageHeader
        title={b.event_type.title}
        renderLink={crumbLink}
        breadcrumbs={[{ label: t("title"), href: "/app/bookings" }]}
        meta={
          <>
            <Badge
              dot
              tone={b.status === "confirmed" ? "success" : b.status === "pending_approval" ? "warning" : "neutral"}
            >
              {t(`status.${b.status}`)}
            </Badge>
            <span className="text-sm text-muted">{source.has(b.source) ? source(b.source) : b.source}</span>
          </>
        }
      />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="space-y-6">
          <Card className="space-y-2 p-5">
            <p className="text-lg font-semibold tabular-nums">
              {f.dateTime(b.start)} — {f.time(b.end)}
            </p>
            <p className="text-sm text-muted">
              {f.digits(b.duration_min)} {t("min")} · {t(`location.${b.location_kind}`)} · {b.guest_time_zone}
            </p>
            {b.hosts.length > 1 || b.hosts[0] ? (
              <p className="text-sm">
                {t("hosts")}: {b.hosts.map((h) => h.display_name).join("، ")}
              </p>
            ) : null}
            {b.external_ref ? (
              <p className="text-sm">
                {t("reference")}:{" "}
                <span dir="ltr" className="font-mono">
                  {b.external_ref}
                </span>
              </p>
            ) : null}
            {b.agent_run_id ? (
              <p className="text-sm">
                {t("byAssistant", { agent: b.agent_run_id })}
                {b.approval_id ? ` · ${t("approved")}` : ""}
              </p>
            ) : null}
            <RoomAccess
              kind={b.location_kind}
              status={b.status}
              url={b.location?.url}
              jitsiBase={typeof me?.providers.jitsi_base_url === "string" ? me.providers.jitsi_base_url : undefined}
            />
            {b.status === "confirmed" && (b.location_kind === "meet" || b.location_kind === "zoom_managed") && (
              <MeetAccess provider={b.location_kind} key={b.id} host url={b.location?.url} write={b.calendar_write} />
            )}
            {b.calendar_write === "failed" ? (
              <Badge tone="danger">{t("notWritten")}</Badge>
            ) : b.calendar_write === "ok" ? (
              <Badge tone="success">{t("inCalendar")}</Badge>
            ) : null}
            {b.conflict ? <Badge tone="warning">{t("conflict")}</Badge> : null}
          </Card>
          <Card className="space-y-2 p-5">
            <SectionTitle className="font-semibold">{t("guest")}</SectionTitle>
            {b.guest.deleted ? (
              <p className="text-muted">{t("deletedGuest")}</p>
            ) : (
              <dl className="grid gap-2 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-muted">{t("name")}</dt>
                  <dd>{b.guest.name}</dd>
                </div>
                {b.guest.phone ? (
                  <div>
                    <dt className="text-muted">{t("phone")}</dt>
                    <dd dir="ltr" className="text-start">
                      {b.guest.phone}
                    </dd>
                  </div>
                ) : null}
                {b.guest.email ? (
                  <div>
                    <dt className="text-muted">{t("email")}</dt>
                    <dd dir="ltr" className="text-start">
                      {b.guest.email}
                    </dd>
                  </div>
                ) : null}
                {Object.entries(b.guest.answers ?? {}).map(([k, v]) => (
                  <div key={k} className="sm:col-span-2">
                    <dt className="text-muted">{label(k)}</dt>
                    <dd>{Array.isArray(v) ? v.join("، ") : String(v)}</dd>
                  </div>
                ))}
              </dl>
            )}
            {b.questions_as_asked === false && Object.keys(b.guest.answers ?? {}).length ? (
              <p className="text-xs text-muted">{t("questionsToday")}</p>
            ) : null}
            {b.guest.phone === undefined && !b.guest.deleted ? (
              <p className="text-xs text-muted">{t("noContact")}</p>
            ) : null}
          </Card>
          {b.history?.length ? (
            <Card className="p-5">
              <SectionTitle className="mb-2 font-semibold">{t("history")}</SectionTitle>
              <ol className="space-y-1 text-sm">
                {b.history.map((h, i) => (
                  <li key={`${h.type}${i}`} className="tabular-nums">
                    <span className="text-muted">{f.dateTime(h.at)}</span> · {t(`events.${h.type}`)} ·{" "}
                    {t(`actors.${h.actor}`)}
                    {h.approval_id ? ` · ${t("approved")}` : ""}
                  </li>
                ))}
              </ol>
            </Card>
          ) : null}
        </div>
        {active || b.status === "completed" || b.status === "no_show" ? (
          <BookingActions
            booking={b}
            tz={me?.host?.time_zone ?? "Asia/Tehran"}
            team={b.hosts.length > 0 && b.can_reassign === true}
          />
        ) : null}
      </div>
    </>
  );
}
