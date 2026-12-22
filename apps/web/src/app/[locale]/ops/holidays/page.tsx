import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { get } from "@/lib/v";
import { enterHolidaySet, publishHolidaySet } from "../actions";

type Props = { params: Promise<{ locale: string }> };
interface HolidaySet {
  id: string;
  region: string;
  year: number;
  version: number;
  status: string;
  source: string;
  days: { date: string; title_fa: string; tentative?: boolean }[];
  entered_by: string;
  published_by: string | null;
}

export default async function HolidaysPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("ops");
  const { items } = await get<{ items: HolidaySet[] }>("/v1/ops/holiday-sets");
  return (
    <>
      <PageHeader title={t("holidays.title")} description={t("holidays.description")} />
      <div className="space-y-4">
        {items.map((s) => (
          <Card key={s.id} className="p-5">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="font-semibold">
                <span dir="ltr">
                  {s.region} {s.year}
                </span>{" "}
                · v{s.version}
              </h2>
              <Badge tone={s.status === "published" ? "success" : "warning"}>{t(`status.${s.status}`)}</Badge>
              <span className="text-sm text-muted" dir="ltr">
                {s.source}
              </span>
              {s.status === "draft" ? (
                <ActionButton size="sm" className="ms-auto" action={publishHolidaySet} fields={{ id: s.id }}>
                  {t("publish")}
                </ActionButton>
              ) : null}
            </div>
            <ul className="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
              {s.days.map((d) => (
                <li key={d.date}>
                  <span dir="ltr" className="tabular-nums text-muted">
                    {d.date}
                  </span>{" "}
                  {d.title_fa}
                  {d.tentative ? <span className="text-warning"> ({t("tentative")})</span> : null}
                </li>
              ))}
            </ul>
            <p className="mt-2 text-xs text-muted">{t("twoPerson", { by: s.entered_by })}</p>
          </Card>
        ))}
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("holidays.enter")}</SectionTitle>
          <ActionForm action={enterHolidaySet}>
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label={t("region")}>
                <Input name="region" ltr defaultValue="IR" required />
              </Field>
              <Field label={t("year")} hint={t("yearHint")}>
                <Input name="year" ltr type="number" min={1300} max={1500} required />
              </Field>
              <Field label={t("source")}>
                <Input name="source" ltr required />
              </Field>
            </div>
            <Field label={t("holidays.days")} hint={t("holidays.daysHint")} className="mt-3">
              <textarea
                name="days"
                required
                rows={6}
                dir="ltr"
                className="w-full rounded-control border border-line bg-surface p-3 font-mono text-sm"
                placeholder={"2027-03-21 نوروز\n2027-03-22 نوروز"}
              />
            </Field>
            <SubmitButton className="mt-3">{t("enter")}</SubmitButton>
          </ActionForm>
        </Card>
      </div>
    </>
  );
}
