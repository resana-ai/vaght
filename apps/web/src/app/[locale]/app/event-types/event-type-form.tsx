"use client";

import { availability, roomUrl, type MeetingAccess, type Place } from "@/lib/meeting-locations";
import { LocationPicker } from "./location-picker";
import { Card } from "@resana/ui/card";
import { Field } from "@resana/ui/field";
import { Input, Textarea } from "@resana/ui/input";
import { NativeSelect } from "@resana/ui/select";
import { SwitchField } from "@resana/ui/switch";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Refine } from "@/components/refine";
import { ActionForm, SubmitButton, useFieldError } from "@/components/action-form";
import type { FormAction } from "@/lib/action-result";
import type { EventType, Schedule } from "@/lib/types";
import { DurationField, ExtraPlaces, QuestionBuilder, SpanField } from "./event-type-parts";

function Fields({ et, access, schedules }: { et?: EventType; access: MeetingAccess; schedules: Schedule[] }) {
  const t = useTranslations("eventTypes");
  const loc = et?.locations[0];
  const [place, setPlace] = useState<Place>(loc?.kind ?? "custom");
  const [urls, setUrls] = useState<Partial<Record<Place, string>>>({});
  const enteredUrl = urls[place] ?? (loc?.kind === place ? (loc.url ?? "") : "");
  const state = availability(place, access);
  const invalid = state !== "ready" || ((place === "teams" || place === "zoom") && !roomUrl(place, enteredUrl.trim()));
  const router = useRouter();
  useEffect(() => {
    if (state !== "setup" && state !== "restricted") return;
    const reviewOnReturn = () => router.refresh();
    window.addEventListener("focus", reviewOnReturn);
    return () => window.removeEventListener("focus", reviewOnReturn);
  }, [state, router]);
  return (
    <div className="grid gap-5">
      {et ? (
        <>
          <input type="hidden" name="id" value={et.id} />
          <input type="hidden" name="version" value={et.version} />
        </>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t("fields.title")} required error={useFieldError("title")}>
          <Input name="title" required minLength={2} maxLength={120} defaultValue={et?.title} />
        </Field>
        <Field label={t("slug")} required hint={t("slugHint")} error={useFieldError("slug")}>
          <Input name="slug" ltr required pattern="[a-z0-9-]{1,60}" defaultValue={et?.slug} />
        </Field>
      </div>
      <Field label={t("fields.description")} optional>
        <Textarea name="description" rows={3} maxLength={2000} defaultValue={et?.description ?? ""} />
      </Field>
      <Refine target="description" surface="event-description" field="Description on a public booking page" />
      <DurationField initial={et?.durations ?? [30]} />
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label={t("step")}>
          <NativeSelect name="slot_step_min" defaultValue={String(et?.slot_step_min ?? 15)}>
            {[...new Set([5, 10, 15, 20, 30, 60, et?.slot_step_min ?? 15])]
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
          </NativeSelect>
        </Field>
        <Field label={t("status")}>
          <NativeSelect name="status" defaultValue={et?.status ?? "active"}>
            <option value="active">{t("statuses.active")}</option>
            <option value="hidden">{t("statuses.hidden")}</option>
            <option value="archived">{t("statuses.archived")}</option>
          </NativeSelect>
        </Field>
        <Field label={t("contactRequired")}>
          <NativeSelect name="contact_required" defaultValue={et?.contact_required ?? "any"}>
            <option value="any">{t("contact.any")}</option>
            <option value="phone">{t("contact.phone")}</option>
            <option value="email">{t("contact.email")}</option>
          </NativeSelect>
        </Field>
      </div>
      <LocationPicker
        access={access}
        value={place}
        onChange={setPlace}
        existing={loc}
        enteredUrl={enteredUrl}
        onUrl={(url) => setUrls((previous) => ({ ...previous, [place]: url }))}
      />
      <ExtraPlaces initial={et?.locations ?? []} main={place} access={access} />
      <SwitchField
        name="requires_approval"
        label={t("approval")}
        description={t("approvalHint")}
        defaultChecked={et?.requires_approval ?? false}
      />
      <div className="grid gap-4 sm:grid-cols-3">
        <SpanField
          name="min_notice"
          label={t("minNotice")}
          hint={t("minNoticeHint")}
          minutes={et?.min_notice_min ?? 240}
        />
        <Field label={t("window")} hint={t("days")} error={useFieldError("window_days")}>
          <Input name="window_days" ltr type="number" min={1} max={180} defaultValue={et?.window_days ?? 60} />
        </Field>
        <SpanField
          name="cutoff"
          label={t("cutoff")}
          hint={t("cutoffHint")}
          minutes={et?.self_service_cutoff_min ?? 120}
        />
      </div>
      <QuestionBuilder initial={et?.questions ?? []} />
      <Field label={t("hostNote")} optional hint={t("hostNoteHint")}>
        <Textarea name="host_note" rows={2} maxLength={500} defaultValue={et?.host_note ?? ""} />
      </Field>
      <Refine target="host_note" surface="host-note" field="Note to a guest before a meeting" />
      <details className="group rounded-card border border-line">
        <summary className="flex cursor-pointer items-center gap-2 p-4 text-sm font-semibold">
          <SlidersHorizontal size={16} aria-hidden /> {t("moreOptions")}
          <ChevronDown size={16} aria-hidden className="ms-auto group-open:rotate-180" />
        </summary>
        <div className="grid gap-5 border-t border-line p-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t("bufferBefore")} hint={t("bufferHint")}>
              <Input name="buffer_before" ltr type="number" min={0} max={120} defaultValue={et?.buffer_before ?? 0} />
            </Field>
            <Field label={t("bufferAfter")}>
              <Input name="buffer_after" ltr type="number" min={0} max={120} defaultValue={et?.buffer_after ?? 0} />
            </Field>
            <Field label={t("dailyCap")} optional>
              <Input name="daily_cap" ltr type="number" min={1} max={100} defaultValue={et?.daily_cap ?? ""} />
            </Field>
            <Field label={t("weeklyCap")} optional>
              <Input name="weekly_cap" ltr type="number" min={1} max={500} defaultValue={et?.weekly_cap ?? ""} />
            </Field>
            {et?.owner === "team" ? null : (
              <Field label={t("schedule")} hint={t("scheduleHint")}>
                <NativeSelect name="schedule_id" defaultValue={et?.schedule_id ?? ""}>
                  <option value="">{t("scheduleDefault")}</option>
                  {et?.schedule_id && !schedules.some((s) => s.id === et.schedule_id) ? (
                    <option value={et.schedule_id}>{et.schedule_id}</option>
                  ) : null}
                  {schedules.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
            )}
            <Field label={t("stale")} hint={t("staleHint")}>
              <NativeSelect name="stale_calendar_policy" defaultValue={et?.stale_calendar_policy ?? ""}>
                <option value="">{t("stalePolicies.default")}</option>
                <option value="accept">{t("stalePolicies.accept")}</option>
                <option value="block">{t("stalePolicies.block")}</option>
              </NativeSelect>
            </Field>
          </div>
          <Field label={t("privacyNote")} optional hint={t("privacyNoteHint")}>
            <Textarea name="privacy_note" rows={2} maxLength={300} defaultValue={et?.privacy_note ?? ""} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <SwitchField
              name="require_phone_otp"
              label={t("otp")}
              description={t("otpHint")}
              defaultChecked={et?.require_phone_otp ?? false}
            />
            <SwitchField
              name="allow_agent_bookings"
              label={t("agents")}
              description={t("agentsHint")}
              defaultChecked={et?.allow_agent_bookings ?? true}
            />
          </div>
        </div>
      </details>
      <div>
        <SubmitButton disabled={invalid}>{et ? t("save") : t("create")}</SubmitButton>
      </div>
    </div>
  );
}

export function EventTypeForm({
  action,
  et,
  access,
  schedules,
}: {
  action: FormAction;
  et?: EventType;
  access: MeetingAccess;
  schedules: Schedule[];
}) {
  return (
    <Card className="p-5">
      <ActionForm key={et?.id ?? "new"} action={action}>
        <Fields et={et} schedules={schedules} access={{ ...access, team: et?.owner === "team" }} />
      </ActionForm>
    </Card>
  );
}
