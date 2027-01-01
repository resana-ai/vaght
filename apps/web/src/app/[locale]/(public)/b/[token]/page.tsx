import { PageTitle } from "@resana/ui/page-art";
import { CalendarClock, CalendarPlus } from "lucide-react";
import { RoomAccess } from "@/components/room-access";
import { PhoneCall } from "@/components/phone-call";
import { isSharedRoom } from "@/lib/meeting-locations";
import { MeetAccess } from "@/components/meet-access";
import { Alert } from "@resana/ui/alert";
import { Badge } from "@resana/ui/badge";
import { Button } from "@resana/ui/button";
import { Card, CardContent } from "@resana/ui/card";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ManageActions } from "@/components/manage-actions";
import { Link } from "@/i18n/navigation";
import { pub } from "@/lib/pub";

type Props = { params: Promise<{ locale: string; token: string }> };

interface View {
  id: string;
  status: string;
  event_type: { id: string; title: string; duration_min: number };
  host_names: string[] | null;
  display: {
    guest: string;
    host: string;
    both: string;
    host_guest_calendar?: string;
  };
  guest_time_zone: string;
  host_time_zone: string;
  location: { kind: string; url?: string; address?: string; map_url?: string; phone_by?: "host" | "guest" | null };
  calendar_write?: string;
  can_change: boolean;
  reschedules_left: number;
  attendance_confirmed: boolean;
  host_note: string | null;
  proposal: { alternatives: string[] } | null;
}

export const metadata = { robots: { index: false, follow: false } };

const TONE: Record<string, "success" | "warning" | "danger" | "neutral"> = {
  confirmed: "success",
  pending_approval: "warning",
  cancelled: "danger",
  rescheduled: "neutral",
  completed: "neutral",
  no_show: "danger",
};

export default async function ManagePage({ params }: Props) {
  const { locale, token } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("manage");
  const book = await getTranslations("book");
  const res = await pub<View>(`bookings/${token}`);
  if (res.status !== 200) notFound();
  const b = res.body;
  const canReschedule = b.can_change && b.reschedules_left > 0;
  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageTitle className="text-2xl font-bold" device="meeting">
        {b.event_type.title}
      </PageTitle>
      <Card>
        <CardContent className="space-y-3 pt-4">
          <Badge tone={TONE[b.status] ?? "neutral"} dot>
            {t(`status.${b.status}`)}
          </Badge>
          {b.status === "pending_approval" ? <p className="text-sm text-muted">{book("requestedBody")}</p> : null}
          <div>
            <p className="text-sm text-muted">
              {book("when")} · <bdi dir="ltr">{b.guest_time_zone}</bdi>
            </p>
            <p className="text-lg font-semibold">{b.display.guest}</p>
          </div>
          {b.guest_time_zone !== b.host_time_zone ? (
            <div>
              <p className="text-sm text-muted">
                {book("hostTime")} · <bdi dir="ltr">{b.host_time_zone}</bdi>
              </p>
              <p>{b.display.host_guest_calendar ?? b.display.host}</p>
            </div>
          ) : null}
          {b.host_names ? <p className="text-sm text-muted">{b.host_names.join("، ")}</p> : null}
          {isSharedRoom(b.location.kind) ? (
            <RoomAccess status={b.status} kind={b.location.kind} url={b.location.url} />
          ) : b.status === "confirmed" && (b.location.kind === "meet" || b.location.kind === "zoom_managed") ? (
            <MeetAccess
              provider={b.location.kind}
              key={b.id}
              guestToken={token}
              url={b.location.url}
              write={b.calendar_write}
            />
          ) : b.status === "confirmed" && b.location.kind === "phone" ? (
            <p className="text-sm">
              <PhoneCall caller={b.location.phone_by} />
            </p>
          ) : b.status === "confirmed" ? (
            <p className="text-sm">
              {b.location.url ? (
                <a className="text-accent underline" href={b.location.url} target="_blank" rel="noopener noreferrer">
                  {b.location.url}
                </a>
              ) : null}
              {b.location.address ? <span>{b.location.address}</span> : null}
              {!b.location.url && !b.location.address ? <span className="text-muted">{t("linkLater")}</span> : null}
              {b.location.map_url ? (
                <>
                  {" "}
                  ·{" "}
                  <a
                    className="text-accent underline"
                    href={b.location.map_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {t("map")}
                  </a>
                </>
              ) : null}
            </p>
          ) : null}
          {b.host_note ? (
            <p className="whitespace-pre-line rounded-control bg-surface-2 p-3 text-sm">{b.host_note}</p>
          ) : null}
        </CardContent>
      </Card>
      {b.proposal ? (
        <Alert
          tone="warning"
          title={t("proposalTitle")}
          action={
            canReschedule ? (
              <Button asChild size="sm">
                <Link href={`/b/${token}/reschedule`} prefetch={false}>
                  <CalendarClock aria-hidden /> {t("pickNew")}
                </Link>
              </Button>
            ) : undefined
          }
        >
          {canReschedule ? t("proposalBody") : t("proposalClosed")}
        </Alert>
      ) : null}
      {b.status === "confirmed" ? (
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline">
            <a href={`/api/v/bookings/${token}/ics`}>
              <CalendarPlus aria-hidden /> {t("addIcs")}
            </a>
          </Button>
        </div>
      ) : null}
      <ManageActions
        token={token}
        status={b.status}
        canChange={b.can_change}
        canReschedule={canReschedule}
        attended={b.attendance_confirmed}
      />
      {b.status === "confirmed" && b.can_change ? (
        <p className="text-xs text-muted">{t("reschedulesLeft", { n: b.reschedules_left })}</p>
      ) : null}
    </div>
  );
}
