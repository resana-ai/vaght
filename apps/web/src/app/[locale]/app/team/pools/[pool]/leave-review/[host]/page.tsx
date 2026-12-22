import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { Field } from "@resana/ui/field";
import { NativeSelect } from "@resana/ui/select";
import { PageHeader } from "@resana/ui/page-header";
import { CalendarClock, LockKeyhole } from "lucide-react";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionForm, SubmitButton } from "@/components/action-form";
import { Link } from "@/i18n/navigation";
import { formatter } from "@/lib/format";
import { get } from "@/lib/v";
import { reassign } from "@/app/[locale]/app/bookings/actions";

interface Coverage {
  host: string;
  until: string | null;
  zone: string;
  next_cursor: string | null;
  items: {
    kind: "team" | "personal";
    title: string | null;
    booking_id: string | null;
    version: number | null;
    start: string;
    end: string;
    can_reassign: boolean;
    candidates: { host_id: string; name: string; available: boolean }[];
  }[];
}
type Props = {
  params: Promise<{ locale: string; pool: string; host: string }>;
  searchParams: Promise<{ cursor?: string }>;
};

export default async function CoveragePage({ params, searchParams }: Props) {
  const { locale, pool, host } = await params;
  if (![pool, host].every((id) => /^[a-zA-Z0-9_-]{1,40}$/.test(id))) notFound();
  setRequestLocale(locale);
  const { cursor } = await searchParams;
  const t = await getTranslations("team");
  const review = await get<Coverage>(`/v1/pools/${pool}/members/${host}/coverage`, { cursor });
  const f = formatter(locale, { tz: review.zone });
  const url = `/app/team/pools/${pool}/leave-review/${host}`;
  return (
    <>
      <Link href="/app/team/pools" className="text-sm underline underline-offset-4">
        {t("pools")}
      </Link>
      <PageHeader title={t("coverage")} description={t("coverageInfo")} />
      <div className="space-y-4">
        <h2 className="font-semibold">
          {review.until
            ? t("coverageUntil", {
                name: review.host,
                date: f.dateTime(review.until),
              })
            : review.host}{" "}
          · <bdi dir="ltr">{review.zone}</bdi>
        </h2>
        {review.items.length === 0 && (
          <p role="status" className="text-muted">
            {t("coverageClear")}
          </p>
        )}
        {review.items.map((row) => {
          const personal = row.kind === "personal";
          const Icon = personal ? LockKeyhole : CalendarClock;
          const candidates = row.candidates.filter((c) => c.available);
          return (
            <Card key={row.booking_id ?? row.start} className="space-y-3 p-5">
              <h3 className="flex items-center gap-2 font-medium">
                <Icon aria-hidden className="size-4" />
                {personal ? t("personal") : (row.title ?? t("restricted"))}
              </h3>
              <p className="text-sm tabular-nums">
                <time dateTime={row.start}>{f.dateTime(row.start)}</time> –{" "}
                <time dateTime={row.end}>{f.dateTime(row.end)}</time>
              </p>
              {row.booking_id && (
                <Link
                  className="inline-block text-sm underline underline-offset-4"
                  href={`/app/bookings/${row.booking_id}`}
                >
                  {t("coverageReview")}
                </Link>
              )}
              {row.candidates.length > 0 && (
                <ul className="space-y-2">
                  {row.candidates.map((c) => (
                    <li key={c.host_id} className="flex flex-wrap items-center gap-2">
                      {c.name}
                      <Badge tone={c.available ? "success" : "warning"}>
                        {t(c.available ? "coverageFree" : "coverageBusy")}
                      </Badge>
                    </li>
                  ))}
                </ul>
              )}
              {personal ? (
                <p className="text-sm text-muted">{t("coverageOwner")}</p>
              ) : !candidates.length ? (
                <p className="text-sm text-muted">{t("coverageUnavailable")}</p>
              ) : (
                row.can_reassign &&
                row.booking_id &&
                row.version && (
                  <ActionForm action={reassign} className="flex flex-wrap items-end gap-3">
                    <input type="hidden" name="id" value={row.booking_id} />
                    <input type="hidden" name="coverage_pool_id" value={pool} />
                    <input type="hidden" name="expected_version" value={row.version} />
                    <input type="hidden" name="from_host_id" value={host} />
                    <Field label={t("coverageChoose")}>
                      <NativeSelect required name="to_host_id" defaultValue="">
                        <option disabled value="">
                          {t("coverageChoose")}
                        </option>
                        {candidates.map((c) => (
                          <option key={c.host_id} value={c.host_id}>
                            {c.name}
                          </option>
                        ))}
                      </NativeSelect>
                    </Field>
                    <SubmitButton>{t("coverageConfirm")}</SubmitButton>
                  </ActionForm>
                )
              )}
            </Card>
          );
        })}
        <div className="flex flex-wrap justify-between gap-3 text-sm underline underline-offset-4">
          {cursor && <Link href={url}>{t("coverageFirst")}</Link>}
          {review.next_cursor && (
            <Link href={url + "?cursor=" + encodeURIComponent(review.next_cursor)}>{t("coverageNext")}</Link>
          )}
        </div>
      </div>
    </>
  );
}
