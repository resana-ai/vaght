"use client";

import { IntegrationMark } from "@/components/integration-mark";
import { Alert } from "@resana/ui/alert";
import { Badge } from "@resana/ui/badge";
import { Button } from "@resana/ui/button";
import { Card } from "@resana/ui/card";
import { CopyButton } from "@resana/ui/copy-button";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { SectionTitle } from "@resana/ui/section-title";
import { SwitchField } from "@resana/ui/switch";
import { useTranslations } from "next-intl";
import {
  ArrowDown,
  ArrowUpRight,
  CalendarClock,
  CalendarDays,
  CalendarPlus,
  CircleCheck,
  Info,
  Video,
} from "lucide-react";
import { useEffect, useRef, useState, useTransition } from "react";
import { calendarCheck, canWrite, googleReadiness } from "@/lib/google-calendar";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { DateTimeField } from "@/components/date-time-field";
import { formatter } from "@/lib/format";
import type { CalendarLink, CalendarList } from "@/lib/types";
import { addTestEvent, connectCalendar, createFeed, disconnect, resync, revokeFeed, setRole } from "./actions";

export function GoogleSetup({
  links,
  enabled,
  recovery,
}: {
  links: CalendarLink[];
  enabled: boolean;
  recovery?: CalendarList["google_reconnect"];
}) {
  const t = useTranslations("calendars");
  const ready = googleReadiness(links);
  const target = links.find((l) => l.provider === "google" && l.write_target);
  const steps = [
    {
      icon: CalendarDays,
      title: t("account"),
      ok: ready.linked,
      note: ready.linked ? t("primary") : ready.pending ? t("awaitConsent") : t("accountHint"),
    },
    {
      icon: CalendarClock,
      title: t("busyOnly"),
      ok: ready.conflicts,
      note: ready.conflicts ? t("conflictsOn") : t("conflictsOff"),
    },
    {
      icon: Video,
      title: "Google Meet",
      ok: ready.meet && enabled,
      note:
        ready.meet && enabled
          ? t("videoReady")
          : target && !ready.meet
            ? t(`checkResults.${calendarCheck(target)}`)
            : ready.authorized
              ? t("chooseTarget")
              : t("videoHint"),
    },
  ];
  return (
    <section id="google" aria-labelledby="google-setup" className="space-y-5 border-y border-line py-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="google-setup" dir="ltr" className="inline-flex items-center gap-3 text-xl font-semibold">
          <IntegrationMark provider="google" size={28} />
          Google Calendar
        </h2>
        <a className="inline-flex items-center gap-2 text-sm text-muted hover:underline" href="#calendar-links">
          {t("manageAccess")} <ArrowDown size={14} aria-hidden />
        </a>
      </div>
      {recovery && (
        <Alert tone="warning">
          <bdi>{recovery.label}</bdi> · {t("checkResults.reconnect")}
        </Alert>
      )}
      <ul className="grid gap-4 md:grid-cols-3 md:gap-6">
        {steps.map(({ icon: Icon, title, ok, note }) => (
          <li key={title} className="min-w-0 space-y-2">
            <div className="flex items-center gap-2 text-sm font-medium">
              {Icon === Video ? <IntegrationMark provider="meet" /> : <Icon size={17} strokeWidth={1.5} aria-hidden />}
              {title}
              {ok ? <CircleCheck className="ms-auto" size={16} aria-label={t("ready")} /> : null}
            </div>
            <p className="text-sm leading-6 text-muted">{note}</p>
          </li>
        ))}
      </ul>
      {enabled && <CheckConsent links={links} />}
      {!enabled ? (
        <p className="flex items-start gap-2 text-sm text-muted">
          <Info className="mt-0.5 shrink-0" size={16} aria-hidden /> {t("disabled")}
        </p>
      ) : ready.pending ? null : (
        <ActionForm action={connectCalendar} className="space-y-4" aria-label={t("googleConnect")}>
          <input type="hidden" name="provider" value="google" />
          <fieldset className="grid gap-2 sm:grid-cols-2">
            <legend className="mb-2 text-sm font-semibold">{t("permission")}</legend>
            {[
              { value: "false", label: t("busyOnly"), hint: t("busyHint") },
              { value: "true", label: t("eventsMeet"), hint: t("eventsHint") },
            ].map(({ value, label, hint }) => (
              <label
                key={value}
                className="flex cursor-pointer items-start gap-3 rounded-lg border border-line p-4 has-checked:border-current has-checked:bg-surface focus-within:outline-2"
              >
                <input
                  type="radio"
                  name="write"
                  value={value}
                  defaultChecked={value === "false"}
                  className="mt-1 size-4 shrink-0 accent-current"
                />
                <span className="space-y-1 text-sm">
                  <span className="block font-medium">{label}</span>
                  <span className="block leading-6 text-muted">{hint}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <div className="flex flex-wrap items-center gap-3">
            <SubmitButton>
              {t(recovery ? "reconnect" : "googleConnect")} <ArrowUpRight aria-hidden size={16} />
            </SubmitButton>
            <span className="max-w-xl text-xs leading-5 text-muted">{t("disclosure")}</span>
          </div>
        </ActionForm>
      )}
    </section>
  );
}

/** One consent check on a return visit. Pending or denied grants remain visible for recovery. */
function CheckConsent({ links }: { links: CalendarLink[] }) {
  const t = useTranslations("calendars");
  const checked = useRef(new Set<string>());
  const [checking, startCheck] = useTransition();
  const [status, setStatus] = useState<string>();
  useEffect(() => {
    for (const link of links) {
      if (link.provider !== "google" || link.status !== "pending" || checked.current.has(link.id)) continue;
      checked.current.add(link.id);
      startCheck(async () => {
        const form = new FormData();
        form.set("id", link.id);
        try {
          const result = await resync(form);
          setStatus(result.ok ? (result.data?.status ?? "pending") : "error");
        } catch {
          setStatus("error");
        }
      });
    }
  }, [links]);
  if (!checking && !status) return null;
  if (!checking && status === "pending" && !links.some((link) => link.status === "pending")) return null;
  return (
    <p role="status" className="border-s-2 border-current ps-3 text-sm leading-6">
      {checking
        ? t("checking")
        : status === "active"
          ? t("connected")
          : status === "revoked"
            ? t("revokedHint")
            : status === "pending"
              ? t("pendingHint")
              : t("failedCheck")}
    </p>
  );
}

interface Provider {
  provider: string;
  name_fa: string;
  name_en: string;
  access_fa: string;
  access_en: string;
  available: boolean;
  note: string | null;
}

export function ConnectCard({ providers, locale }: { providers: Provider[]; locale: "fa" | "en" }) {
  const t = useTranslations("calendars");
  if (!providers.length) return null;
  return (
    <Card className="space-y-4 p-5">
      <SectionTitle className="font-semibold">{t("connect")}</SectionTitle>
      <p className="text-sm text-muted">{t("connectHint")}</p>
      <ul className="grid gap-3 md:grid-cols-2">
        {providers.map((p) => (
          <li key={p.provider} className="rounded-control border border-line p-4">
            <ActionForm action={connectCalendar}>
              <input type="hidden" name="provider" value={p.provider} />
              <p className="flex items-center gap-2 font-medium">
                <IntegrationMark provider={p.provider} />
                {locale === "fa" ? p.name_fa : p.name_en}
              </p>
              <p className="mb-3 mt-1 text-sm text-muted">{locale === "fa" ? p.access_fa : p.access_en}</p>
              {p.available ? (
                <div className="space-y-3">
                  {p.provider !== "fake" ? (
                    <SwitchField name="write" label={t("writeEvents")} description={t("writeEventsHint")} />
                  ) : null}
                  <SubmitButton variant="outline">{t("connectButton")}</SubmitButton>
                </div>
              ) : (
                <Badge tone="neutral">{t("notYet")}</Badge>
              )}
            </ActionForm>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function CalendarRow({
  link,
  locale,
  zone = "Asia/Tehran",
  testCalendar,
}: {
  link: CalendarLink;
  zone?: string;
  locale: string;
  testCalendar: boolean;
}) {
  const t = useTranslations("calendars");
  const f = formatter(locale, { tz: zone });
  const google = link.provider === "google";
  const editable = link.provider !== "internal" && link.status === "active";
  return (
    <li className="space-y-3 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <IntegrationMark provider={link.provider} size={22} />
        <span className="min-w-0 flex-1 font-medium">
          {link.provider === "internal" ? t("providers.internal") : link.label}
          {link.provider !== "internal" && (
            <span className="ms-2 text-sm font-normal text-muted">{t(`providers.${link.provider}`)}</span>
          )}
        </span>
        <Badge tone={link.status === "active" ? "success" : link.status === "pending" ? "warning" : "danger"} dot>
          {t(`status.${link.status}`)}
        </Badge>
        {google && <Badge tone="neutral">{link.scope_level === "events" ? t("eventsMeet") : t("busyOnly")}</Badge>}
        {link.write_target ? <Badge tone="info">{t("writeTarget")}</Badge> : null}
        <span className="text-sm text-muted">
          {t("lastSync")}: {link.last_synced_at ? f.dateTime(link.last_synced_at) + " · " + zone : "—"}
        </span>
      </div>
      {link.provider !== "internal" && (
        <p role="status" className="text-sm leading-6">
          {t(`checkResults.${calendarCheck(link)}`)}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-4">
        {editable && (
          <ActionForm key={String(link.write_target) + String(link.check_conflicts)} action={setRole}>
            <input type="hidden" name="id" value={link.id} />
            <input type="hidden" name="check_conflicts_set" value="1" />
            {canWrite(link) && <input type="hidden" name="write_target_set" value="1" />}
            <div className="flex flex-wrap items-center gap-4">
              <SwitchField name="check_conflicts" label={t("checkConflicts")} defaultChecked={link.check_conflicts} />
              {canWrite(link) ? (
                <SwitchField name="write_target" label={t("writeTarget")} defaultChecked={link.write_target} />
              ) : null}
              <SubmitButton size="sm" variant="outline">
                {t("saveRoles")}
              </SubmitButton>
            </div>
          </ActionForm>
        )}
        {link.provider !== "internal" ? (
          <>
            {link.status !== "revoked" && (
              <ActionButton size="sm" variant="ghost" action={resync} fields={{ id: link.id }}>
                {t("testConnection")}
              </ActionButton>
            )}
            <ActionButton
              size="sm"
              variant="danger-ghost"
              action={disconnect}
              fields={{ id: link.id }}
              confirm={{
                title: t("disconnectTitle"),
                description: t("disconnectBody"),
                label: t("disconnect"),
                tone: "danger",
              }}
            >
              {t("disconnect")}
            </ActionButton>
          </>
        ) : null}
      </div>
      {testCalendar && link.provider === "fake" ? <TestEvent id={link.id} /> : null}
    </li>
  );
}

function TestEvent({ id }: { id: string }) {
  const t = useTranslations("calendars");
  return (
    <ActionForm action={addTestEvent} reset className="rounded-control bg-surface-2 p-3">
      <input type="hidden" name="id" value={id} />
      <p className="mb-2 text-sm font-medium">{t("testEvent")}</p>
      <div className="grid items-end gap-3 sm:grid-cols-3">
        <Field label={t("start")}>
          <DateTimeField name="start" required />
        </Field>
        <Field label={t("minutes")}>
          <Input name="minutes" type="number" ltr defaultValue={60} min={15} max={480} />
        </Field>
        <SubmitButton size="sm" variant="outline">
          {t("addEvent")}
        </SubmitButton>
      </div>
    </ActionForm>
  );
}

export function Feeds({ feeds }: { feeds: { id: string; created_at: string; last_read_at: string | null }[] }) {
  const t = useTranslations("calendars");
  const [created, setCreated] = useState<{ url: string; webcal_url: string } | null>(null);
  return (
    <Card className="space-y-3 p-5">
      <SectionTitle className="font-semibold">{t("feed")}</SectionTitle>
      <p className="text-sm text-muted">{t("feedHint")}</p>
      {created ? (
        <Alert tone="success" title={t("feedCreated")}>
          <p className="break-all text-sm" dir="ltr">
            {created.webcal_url}
          </p>
          <div className="mt-2 flex gap-2">
            <CopyButton text={created.webcal_url} label={t("copy")} />
            <Button asChild variant="outline">
              <a href={created.webcal_url}>
                <CalendarPlus aria-hidden /> {t("subscribe")}
              </a>
            </Button>
          </div>
        </Alert>
      ) : null}
      <ul className="divide-y divide-line">
        {feeds.map((fd) => (
          <li key={fd.id} className="flex items-center gap-3 py-2 text-sm">
            <span className="flex-1">{t("feedActive")}</span>
            <ActionButton
              size="sm"
              variant="danger-ghost"
              action={revokeFeed}
              fields={{ id: fd.id }}
              confirm={{ title: t("revokeTitle"), description: t("revokeBody"), label: t("revoke"), tone: "danger" }}
            >
              {t("revoke")}
            </ActionButton>
          </li>
        ))}
      </ul>
      <ActionForm action={createFeed} onSuccess={(r) => setCreated(r.data ?? null)}>
        <SubmitButton variant="outline">{t("newFeed")}</SubmitButton>
      </ActionForm>
    </Card>
  );
}
