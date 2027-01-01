import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { crumbLink } from "@/components/app-link";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton } from "@/components/action-form";
import { formatter } from "@/lib/format";
import { publicPreviewPath } from "@/lib/public-preview";
import { getMe, meetingAccess } from "@/lib/session";
import type { EventType, Schedule } from "@/lib/types";
import { get, maybe } from "@/lib/v";
import { duplicateEventType, setStatus, updateEventType } from "../actions";
import { EventTypeForm } from "../event-type-form";

type Props = { params: Promise<{ locale: string; id: string }> };

export default async function EventTypePage({ params }: Props) {
  const { locale, id } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("eventTypes");
  const me = await getMe();
  const f = formatter(locale, { cal: me?.host?.calendar_system, tz: me?.host?.time_zone });
  const et = await get<EventType>(`/v1/event-types/${id}`);
  const team = et.owner === "team" ? await maybe<{ enabled: boolean; slug: string | null }>("/v1/org/team-page") : null;
  const base =
    et.owner === "team"
      ? team?.enabled && team.slug
        ? `/t/${encodeURIComponent(team.slug)}`
        : null
      : me?.host?.username
        ? `/${encodeURIComponent(me.host.username)}`
        : null;
  const publicPath =
    base && et.status !== "archived" ? publicPreviewPath(locale, `${base}/${encodeURIComponent(et.slug)}`) : null;
  const schedules = me?.host ? (await get<{ items: Schedule[] }>("/v1/schedules")).items : [];
  return (
    <>
      <PageHeader
        title={et.title}
        renderLink={crumbLink}
        breadcrumbs={[{ label: t("title"), href: "/app/event-types" }]}
        meta={
          <>
            <Badge tone={et.status === "active" ? "success" : "neutral"} dot>
              {t(`statuses.${et.status}`)}
            </Badge>
            {publicPath ? (
              <a className="text-sm text-accent underline" dir="ltr" href={publicPath} target="_blank" rel="noopener">
                {publicPath}
              </a>
            ) : null}
          </>
        }
        actions={
          <>
            <ActionButton variant="outline" action={duplicateEventType} fields={{ id: et.id }}>
              {t("duplicate")}
            </ActionButton>
            {et.status === "archived" ? null : (
              <ActionButton
                variant="outline"
                action={setStatus}
                fields={{
                  id: et.id,
                  version: String(et.version),
                  status: et.status === "hidden" ? "active" : "hidden",
                }}
              >
                {et.status === "hidden" ? t("show") : t("hide")}
              </ActionButton>
            )}
          </>
        }
      />
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_20rem]">
        <EventTypeForm schedules={schedules} access={await meetingAccess(me)} action={updateEventType} et={et} />
        <Card className="h-fit space-y-2 p-4" aria-label={t("preview")}>
          <SectionTitle className="font-semibold">{t("preview")}</SectionTitle>
          {me?.host?.time_zone ? (
            <bdi dir="ltr" className="text-xs text-muted">
              {me.host.time_zone}
            </bdi>
          ) : null}
          {et.preview?.stale ? <p className="text-xs text-muted">{t("previewStale")}</p> : null}
          {et.preview?.next_slots.length ? (
            <ul className="space-y-1 text-sm tabular-nums">
              {et.preview.next_slots.map((s) => (
                <li key={s}>{f.dateTime(s)}</li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted">{t("previewEmpty")}</p>
          )}
        </Card>
      </div>
    </>
  );
}
