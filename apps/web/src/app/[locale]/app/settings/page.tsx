import { Card } from "@resana/ui/card";
import { CopyButton } from "@resana/ui/copy-button";
import { Checkbox } from "@resana/ui/checkbox";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { NativeSelect } from "@resana/ui/select";
import { PageHeader } from "@resana/ui/page-header";
import { SectionTitle } from "@resana/ui/section-title";
import { SwitchField } from "@resana/ui/switch";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionForm, SubmitButton } from "@/components/action-form";
import { TimeField } from "@/components/date-time-field";
import { getMe } from "@/lib/session";
import type { EventType, Host, Page } from "@/lib/types";
import { get } from "@/lib/v";
import { changeUsername, createEmbed, saveProfile, saveSettings } from "./actions";

type Props = { params: Promise<{ locale: string }> };
interface Settings {
  version: number;
  notify_channels: string[];
  daily_digest_at: string | null;
  guest_as_attendee: boolean;
  stale_calendar_policy: string;
  max_open_bookings_per_phone: number;
  reminder_offsets: number[];
  guest_retention_months: number;
  max_per_day: number | null;
}
interface Embed {
  id: string;
  iframe: string;
  script: string;
  allowed_origins: string[];
  event_type_id: string | null;
}

export default async function SettingsPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("settings");
  const me = await getMe();
  const [host, settings, embeds, types] = await Promise.all([
    get<Host>("/v1/host"),
    get<Settings>("/v1/host/settings"),
    get<{ items: Embed[] }>("/v1/embeds"),
    get<Page<EventType>>("/v1/event-types", { owner: "me", limit: 100 }),
  ]);
  return (
    <>
      <PageHeader title={t("title")} description={t("description")} />
      <div className="space-y-6">
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("profile")}</SectionTitle>
          <ActionForm action={saveProfile}>
            <input type="hidden" name="version" value={host.version} />
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label={t("displayName")}>
                <Input name="display_name" required defaultValue={host.display_name} />
              </Field>
              <Field label={t("headline")} optional>
                <Input name="headline" defaultValue={host.headline ?? ""} />
              </Field>
              <Field label={t("timeZone")}>
                <NativeSelect name="time_zone" defaultValue={host.time_zone}>
                  {Array.from(
                    new Set([
                      host.time_zone,
                      "Asia/Tehran",
                      "Europe/Berlin",
                      "Europe/London",
                      "America/Toronto",
                      "Asia/Dubai",
                    ]),
                  ).map((z) => (
                    <option key={z} value={z}>
                      {z}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label={t("language")}>
                <NativeSelect name="locale" defaultValue={host.locale}>
                  <option value="fa">فارسی</option>
                  <option value="en">English</option>
                </NativeSelect>
              </Field>
              <Field label={t("calendar")}>
                <NativeSelect name="calendar_system" defaultValue={host.calendar_system}>
                  <option value="jalali">{t("jalali")}</option>
                  <option value="gregorian">{t("gregorian")}</option>
                </NativeSelect>
              </Field>
              <Field label={t("pageStatus")}>
                <NativeSelect name="status" defaultValue={host.status}>
                  <option value="active">{t("statuses.active")}</option>
                  <option value="hidden">{t("statuses.hidden")}</option>
                </NativeSelect>
              </Field>
              <Field label={t("email")} optional>
                <Input name="email" ltr type="email" defaultValue={host.email ?? ""} />
              </Field>
              <Field label={t("phone")} optional hint={t("phoneHint")}>
                <Input name="phone" ltr type="tel" defaultValue={host.phone ?? ""} />
              </Field>
            </div>
            <SubmitButton className="mt-4">{t("save")}</SubmitButton>
          </ActionForm>
          <SectionTitle as="h3" className="mb-2 mt-6 text-sm font-semibold">
            {t("address")}
          </SectionTitle>
          <ActionForm action={changeUsername}>
            <div className="grid items-end gap-3 sm:grid-cols-[1fr_auto]">
              <Field label={t("username")} hint={t("usernameHint", { url: me?.public_url ?? "…" })}>
                <Input name="username" ltr defaultValue={host.username} pattern="[a-z0-9-]{3,30}" required />
              </Field>
              <SubmitButton variant="outline">{t("changeAddress")}</SubmitButton>
            </div>
          </ActionForm>
        </Card>
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("notifications")}</SectionTitle>
          <ActionForm action={saveSettings}>
            <input type="hidden" name="version" value={settings.version} />
            <fieldset className="mb-4 flex flex-wrap gap-4">
              <legend className="mb-1 text-sm font-medium">{t("channels")}</legend>
              {/* the notice in Resana is always sent; e-mail is the choice */}
              <input type="hidden" name="notify_channels" value="in_app" />
              <label className="inline-flex items-center gap-2 text-sm">
                <Checkbox checked disabled />
                {t("ch.in_app")}
              </label>
              <label className="inline-flex items-center gap-2 text-sm">
                <Checkbox
                  name="notify_channels"
                  value="email"
                  defaultChecked={settings.notify_channels.includes("email")}
                />
                {t("ch.email")}
              </label>
            </fieldset>
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label={t("reminders")} hint={t("remindersHint")}>
                <Input name="reminders" ltr defaultValue={settings.reminder_offsets.map((m) => m / 60).join(", ")} />
              </Field>
              <Field label={t("digest")} optional>
                <TimeField name="daily_digest_at" optional defaultValue={settings.daily_digest_at ?? ""} />
              </Field>
              <Field label={t("openLimit")}>
                <Input
                  name="max_open_bookings_per_phone"
                  ltr
                  type="number"
                  min={1}
                  max={10}
                  defaultValue={settings.max_open_bookings_per_phone}
                />
              </Field>
              <Field label={t("maxPerDay")} optional>
                <Input name="max_per_day" ltr type="number" min={1} defaultValue={settings.max_per_day ?? ""} />
              </Field>
              <Field label={t("retention")} hint={t("retentionHint")}>
                <Input
                  name="guest_retention_months"
                  ltr
                  type="number"
                  min={3}
                  max={24}
                  defaultValue={settings.guest_retention_months}
                />
              </Field>
              <Field label={t("stalePolicy")}>
                <NativeSelect name="stale_calendar_policy" defaultValue={settings.stale_calendar_policy}>
                  <option value="accept">{t("stale.accept")}</option>
                  <option value="block">{t("stale.block")}</option>
                </NativeSelect>
              </Field>
            </div>
            <div className="mt-3">
              <SwitchField
                name="guest_as_attendee"
                label={t("guestAttendee")}
                description={t("guestAttendeeHint")}
                defaultChecked={settings.guest_as_attendee}
              />
            </div>
            <SubmitButton className="mt-4">{t("save")}</SubmitButton>
          </ActionForm>
        </Card>
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold">{t("embed")}</SectionTitle>
          <p className="text-sm text-muted">{t("embedHint")}</p>
          {embeds.items.map((e) => (
            <div key={e.id} className="space-y-2 rounded-control bg-surface-2 p-3 text-sm">
              <p className="break-all font-mono" dir="ltr">
                {e.script}
              </p>
              <div className="flex flex-wrap gap-2">
                <CopyButton text={e.script} label={t("copyScript")} size="sm" />
                <CopyButton text={e.iframe} label={t("copyIframe")} size="sm" />
                <a className="text-accent underline" href={`/api/embeds/${e.id}/qr`}>
                  {t("qr")}
                </a>
              </div>
            </div>
          ))}
          <ActionForm action={createEmbed} reset>
            <div className="grid items-end gap-3 sm:grid-cols-3">
              <Field label={t("embedTarget")}>
                <NativeSelect name="event_type_id">
                  <option value="">{t("wholePage")}</option>
                  {types.items.map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.title}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label={t("origins")} optional hint={t("originsHint")}>
                <Input name="origins" ltr placeholder="https://example.ir" />
              </Field>
              <SubmitButton variant="outline">{t("createEmbed")}</SubmitButton>
            </div>
          </ActionForm>
        </Card>
        <p className="text-sm text-muted">{t("plan", { plan: me?.plan ?? "—" })}</p>
      </div>
    </>
  );
}
