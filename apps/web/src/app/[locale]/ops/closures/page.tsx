import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { Checkbox } from "@resana/ui/checkbox";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { NativeSelect } from "@resana/ui/select";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { DateTimeField } from "@/components/date-time-field";
import { get } from "@/lib/v";
import { enterClosure, publishClosure, retractClosure } from "../actions";

type Props = { params: Promise<{ locale: string }> };
interface Closure {
  id: string;
  regions: string[];
  dates: string[];
  scopes: string[];
  cause: string;
  source_url: string;
  status: string;
  title_fa: string | null;
  entered_by: string;
  published_by: string | null;
}

export default async function ClosuresPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("ops");
  const { items } = await get<{ items: Closure[] }>("/v1/ops/sudden-closures");
  return (
    <>
      <PageHeader title={t("closures.title")} description={t("closures.description")} />
      <div className="space-y-4">
        {items.map((c) => (
          <Card key={c.id} className="p-5">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="font-semibold">{c.title_fa ?? t(`causes.${c.cause}`)}</h2>
              <Badge tone={c.status === "published" ? "success" : c.status === "retracted" ? "neutral" : "warning"}>
                {t(`status.${c.status}`)}
              </Badge>
              <span className="ms-auto flex gap-2">
                {c.status === "draft" ? (
                  <ActionButton size="sm" action={publishClosure} fields={{ id: c.id }}>
                    {t("publish")}
                  </ActionButton>
                ) : null}
                {c.status === "published" ? (
                  <ActionButton size="sm" variant="outline" action={retractClosure} fields={{ id: c.id }}>
                    {t("retract")}
                  </ActionButton>
                ) : null}
              </span>
            </div>
            <p className="mt-2 text-sm">
              <span dir="ltr" className="tabular-nums">
                {c.dates.join(", ")}
              </span>{" "}
              · <span dir="ltr">{c.regions.join(", ")}</span> · {c.scopes.map((s) => t(`scopes.${s}`)).join("، ")}
            </p>
            <p className="mt-1 break-all text-xs text-muted" dir="ltr">
              {c.source_url}
            </p>
          </Card>
        ))}
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("closures.enter")}</SectionTitle>
          <ActionForm action={enterClosure} reset>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={t("closures.titleLabel")} optional>
                <Input name="title_fa" />
              </Field>
              <Field label={t("closures.cause")}>
                <NativeSelect name="cause" defaultValue="pollution">
                  {(["pollution", "energy", "weather", "mourning", "emergency", "other"] as const).map((c) => (
                    <option key={c} value={c}>
                      {t(`causes.${c}`)}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label={t("closures.regions")} hint="IR-THR, IR-ESF">
                <Input name="regions" ltr required />
              </Field>
              <Field label={t("closures.dates")} hint="2026-12-20, 2026-12-21">
                <Input name="dates" ltr required />
              </Field>
              <Field label={t("closures.sourceUrl")} hint={t("closures.sourceHint")}>
                <Input name="source_url" ltr type="url" required placeholder="https://" />
              </Field>
              <Field label={t("closures.announcedAt")}>
                <DateTimeField name="announced_at" required />
              </Field>
            </div>
            <fieldset className="mt-3 flex flex-wrap gap-4">
              <legend className="mb-1 text-sm font-medium">{t("closures.scopes")}</legend>
              {(["all", "government", "education", "banks"] as const).map((s) => (
                <label key={s} className="inline-flex items-center gap-2 text-sm">
                  <Checkbox name="scopes" value={s} defaultChecked={s === "all"} />
                  {t(`scopes.${s}`)}
                </label>
              ))}
            </fieldset>
            <SubmitButton className="mt-3">{t("enter")}</SubmitButton>
          </ActionForm>
        </Card>
      </div>
    </>
  );
}
