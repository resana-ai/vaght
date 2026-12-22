import { IntegrationMark } from "@/components/integration-mark";
import { Card } from "@resana/ui/card";
import { Checkbox } from "@resana/ui/checkbox";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { SwitchField } from "@resana/ui/switch";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { locationKinds } from "@/lib/meeting-locations";
import { get } from "@/lib/v";
import { addClosure, removeClosure, saveOrg, saveTeamPage } from "../actions";

type Props = { params: Promise<{ locale: string }> };
interface TeamPage {
  slug: string | null;
  display_name: string | null;
  show_members: boolean;
  enabled: boolean;
  url: string | null;
}
interface Org {
  version: number;
  allowed_locations: string[];
  guest_retention_months: number;
}

export default async function TeamPageSettings({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("team");
  const [page, org, closures] = await Promise.all([
    get<TeamPage>("/v1/org/team-page"),
    get<Org>("/v1/org/settings"),
    get<{ items: { id: string; title: string; dates: string[] }[] }>("/v1/org/closures"),
  ]);
  return (
    <>
      <PageHeader title={t("teamPage")} description={t("teamPageDescription")} />
      <div className="space-y-6">
        <Card className="p-5">
          <ActionForm action={saveTeamPage}>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label={t("slug")} hint={page.url ?? t("slugHint")}>
                <Input name="slug" ltr defaultValue={page.slug ?? ""} pattern="[a-z0-9-]{3,40}" />
              </Field>
              <Field label={t("displayName")}>
                <Input name="display_name" defaultValue={page.display_name ?? ""} />
              </Field>
              <SwitchField name="team_page_enabled" label={t("enabled")} defaultChecked={page.enabled} />
              <SwitchField
                name="show_members"
                label={t("showMembers")}
                description={t("showMembersHint")}
                defaultChecked={page.show_members}
              />
            </div>
            <SubmitButton className="mt-4">{t("save")}</SubmitButton>
          </ActionForm>
        </Card>
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold">{t("orgSettings")}</SectionTitle>
          <ActionForm action={saveOrg}>
            <input type="hidden" name="version" value={org.version} />
            <fieldset className="flex flex-wrap gap-4">
              <legend className="mb-1 text-sm font-medium">{t("allowedPlaces")}</legend>
              {locationKinds.map((k) => (
                <label key={k} className="inline-flex items-center gap-2 text-sm">
                  <Checkbox name="allowed_locations" value={k} defaultChecked={org.allowed_locations.includes(k)} />
                  <IntegrationMark provider={k} size={17} />
                  {t(`places.${k}`)}
                </label>
              ))}
            </fieldset>
            <Field label={t("retention")} hint={t("retentionHint")} className="mt-3 max-w-xs">
              <Input
                name="guest_retention_months"
                ltr
                type="number"
                min={3}
                max={24}
                defaultValue={org.guest_retention_months}
              />
            </Field>
            <SubmitButton className="mt-4" variant="outline">
              {t("save")}
            </SubmitButton>
          </ActionForm>
        </Card>
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold">{t("closures")}</SectionTitle>
          <p className="text-sm text-muted">{t("closuresHint")}</p>
          <ul className="divide-y divide-line text-sm">
            {closures.items.map((c) => (
              <li key={c.id} className="flex items-center gap-3 py-2">
                <span className="flex-1">
                  {c.title} · <span dir="ltr">{c.dates.join(", ")}</span>
                </span>
                <ActionButton size="sm" variant="ghost" action={removeClosure} fields={{ id: c.id }}>
                  {t("remove")}
                </ActionButton>
              </li>
            ))}
          </ul>
          <ActionForm action={addClosure} reset>
            <div className="grid items-end gap-3 sm:grid-cols-3">
              <Field label={t("closureTitle")} required>
                <Input name="title" required />
              </Field>
              <Field label={t("closureDates")} hint="2027-03-21, 2027-03-22">
                <Input name="dates" ltr required />
              </Field>
              <SubmitButton variant="outline">{t("add")}</SubmitButton>
            </div>
          </ActionForm>
        </Card>
      </div>
    </>
  );
}
