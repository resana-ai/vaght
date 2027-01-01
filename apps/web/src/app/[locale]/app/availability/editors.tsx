"use client";

import { Alert } from "@resana/ui/alert";
import { Card } from "@resana/ui/card";
import { Checkbox } from "@resana/ui/checkbox";
import { DatePicker } from "@resana/ui/date-picker";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { SectionTitle } from "@resana/ui/section-title";
import { NativeSelect } from "@resana/ui/select";
import { SwitchField } from "@resana/ui/switch";
import { useTranslations } from "next-intl";
import { useRef, useState } from "react";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { DateTimeField } from "@/components/date-time-field";
import type { Schedule } from "@/lib/types";
import { addOverride, closeNowruz, explain, newSchedule, removeOverride, saveSchedule } from "./actions";

const DAYS = ["sat", "sun", "mon", "tue", "wed", "thu", "fri"] as const;
const REGIONS = ["IR-THR", "IR-ESF", "IR-FRS", "IR-KHR", "IR-AZE", "IR-ALB", "IR", "none"];

export function ScheduleEditor({ schedule, timeZones }: { schedule: Schedule; timeZones: string[] }) {
  const t = useTranslations("availability");
  const range = (weekday: number) =>
    schedule.rules
      .filter((r) => r.weekday === weekday)
      .map((r) => `${r.start}-${r.end}`)
      .join(", ");
  return (
    <Card className="p-5">
      <ActionForm action={saveSchedule}>
        <input type="hidden" name="id" value={schedule.id} />
        <input type="hidden" name="version" value={schedule.version} />
        <div className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t("name")}>
              <Input name="name" defaultValue={schedule.name} required />
            </Field>
            <Field label={t("timeZone")}>
              <NativeSelect name="time_zone" defaultValue={schedule.time_zone}>
                {timeZones.map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <fieldset className="grid gap-3 sm:grid-cols-2">
            <legend className="mb-1 text-sm font-medium">{t("weeklyHours")}</legend>
            {DAYS.map((d, i) => (
              <Field key={d} label={t(`days.${d}`)} hint={i === 0 ? t("hoursHint") : undefined}>
                <Input name={`day_${d}`} ltr placeholder="09:00-17:00" defaultValue={range(i)} />
              </Field>
            ))}
          </fieldset>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t("region")} hint={t("regionHint")}>
              <NativeSelect name="region" defaultValue={schedule.region ?? "none"}>
                {REGIONS.map((r) => (
                  <option key={r} value={r}>
                    {t(`regions.${r}`)}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <div className="grid gap-2 self-end">
              <SwitchField
                name="respect_holidays"
                label={t("respectHolidays")}
                defaultChecked={schedule.respect_holidays}
              />
              <SwitchField
                name="respect_sudden_closures"
                label={t("respectClosures")}
                defaultChecked={schedule.respect_sudden_closures}
              />
            </div>
          </div>
          <fieldset className="flex flex-wrap gap-4">
            <legend className="mb-1 text-sm font-medium">{t("closureScopes")}</legend>
            {(["all", "government", "education", "banks"] as const).map((s) => (
              <label key={s} className="inline-flex items-center gap-2 text-sm">
                <Checkbox name="closure_scopes" value={s} defaultChecked={schedule.closure_scopes.includes(s)} />
                {t(`scopes.${s}`)}
              </label>
            ))}
          </fieldset>
          <div>
            <SubmitButton>{t("save")}</SubmitButton>
          </div>
        </div>
      </ActionForm>
    </Card>
  );
}

export function Overrides({ schedule }: { schedule: Schedule }) {
  const t = useTranslations("availability");
  const [date, setDate] = useState<string | null>(null);
  return (
    <Card className="space-y-4 p-5">
      <SectionTitle className="font-semibold">{t("overrides")}</SectionTitle>
      <ActionForm action={addOverride} reset onSuccess={() => setDate(null)}>
        <input type="hidden" name="schedule_id" value={schedule.id} />
        <input type="hidden" name="date" value={date ?? ""} />
        <div className="grid items-end gap-3 sm:grid-cols-4">
          <Field label={t("date")} required>
            <DatePicker value={date ?? undefined} onChange={setDate} clearable={false} />
          </Field>
          <Field label={t("overrideKind")}>
            <NativeSelect name="kind" defaultValue="closed">
              <option value="closed">{t("kinds.closed")}</option>
              <option value="add">{t("kinds.add")}</option>
              <option value="replace">{t("kinds.replace")}</option>
            </NativeSelect>
          </Field>
          <Field label={t("overrideHours")} hint={t("overrideHoursHint")}>
            <Input name="intervals" ltr placeholder="10:00-12:00" />
          </Field>
          <SubmitButton disabled={!date}>{t("addOverride")}</SubmitButton>
        </div>
      </ActionForm>
      {schedule.overrides?.length ? (
        <ul className="divide-y divide-line text-sm">
          {schedule.overrides.map((o) => (
            <li key={o.date} className="flex flex-wrap items-center gap-3 py-2">
              <span className="w-32 tabular-nums" dir="ltr">
                {o.date}
              </span>
              <span className="min-w-0 flex-1">
                {t(`kinds.${o.kind}`)}
                {o.intervals.length ? ` · ${o.intervals.map((i) => `${i.start}-${i.end}`).join(", ")}` : ""}
                {o.note ? ` · ${o.note}` : ""}
              </span>
              <ActionButton
                size="sm"
                variant="ghost"
                action={removeOverride}
                fields={{ schedule_id: schedule.id, date: o.date }}
              >
                {t("remove")}
              </ActionButton>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted">{t("noOverrides")}</p>
      )}
    </Card>
  );
}

export function NowruzSuggestion({ scheduleId, from }: { scheduleId: string; from: string }) {
  const t = useTranslations("availability");
  return (
    <Alert
      tone="info"
      title={t("nowruzTitle")}
      action={
        <ActionButton size="sm" action={closeNowruz} fields={{ schedule_id: scheduleId, from }}>
          {t("nowruzClose")}
        </ActionButton>
      }
    >
      {t("nowruzBody")}
    </Alert>
  );
}

export function NewPlan() {
  const t = useTranslations("availability");
  const [from, setFrom] = useState<string | null>(null);
  const [to, setTo] = useState<string | null>(null);
  return (
    <Card className="space-y-3 p-5">
      <SectionTitle className="font-semibold">{t("newPlan")}</SectionTitle>
      <p className="text-sm text-muted">{t("newPlanHint")}</p>
      <ActionForm action={newSchedule} reset>
        <input type="hidden" name="active_from" value={from ?? ""} />
        <input type="hidden" name="active_to" value={to ?? ""} />
        <div className="grid items-end gap-3 sm:grid-cols-4">
          <Field label={t("name")}>
            <Input name="name" required placeholder={t("ramadan")} />
          </Field>
          <Field label={t("from")}>
            <DatePicker value={from ?? undefined} onChange={setFrom} />
          </Field>
          <Field label={t("to")}>
            <DatePicker value={to ?? undefined} onChange={setTo} />
          </Field>
          <SubmitButton>{t("create")}</SubmitButton>
        </div>
      </ActionForm>
    </Card>
  );
}

export function Explain({ eventTypes, tz }: { eventTypes: { id: string; title: string }[]; tz: string }) {
  const t = useTranslations("availability");
  const [selected, setSelected] = useState(eventTypes[0]?.id ?? "");
  const revision = useRef(0);
  const [answer, setAnswer] = useState<{
    offered: boolean;
    reasons: { code: string; host_id?: string; calendar_link_id?: string }[];
  } | null>(null);
  function clearAnswer() {
    revision.current += 1;
    setAnswer(null);
  }
  async function check(form: FormData) {
    const submitted = revision.current;
    const result = await explain(form);
    if (submitted === revision.current) setAnswer(result.ok ? (result.data ?? null) : null);
    return result;
  }
  return (
    <Card className="space-y-3 p-5">
      <SectionTitle className="font-semibold">{t("why")}</SectionTitle>
      <p className="text-sm text-muted">{t("whyHint")}</p>
      <ActionForm action={check} reset={false}>
        <input type="hidden" name="tz" value={tz} />
        <div className="grid items-end gap-3 sm:grid-cols-3">
          <Field label={t("eventType")}>
            <NativeSelect
              name="event_type_id"
              value={selected}
              onChange={(event) => {
                setSelected(event.target.value);
                clearAnswer();
              }}
            >
              {eventTypes.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.title}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label={t("when")} hint={tz}>
            <DateTimeField name="start" required onChange={clearAnswer} />
          </Field>
          <SubmitButton variant="outline">{t("check")}</SubmitButton>
        </div>
      </ActionForm>
      {answer ? (
        answer.offered ? (
          <Alert tone="success">{t("offered")}</Alert>
        ) : (
          <Alert tone="warning" title={t("notOffered")}>
            <ul className="list-disc ps-5">
              {answer.reasons.map((r, i) => (
                <li key={`${r.code}${i}`}>
                  {t(`reasons.${r.code}`)}
                  {r.host_id ? ` (${r.host_id})` : ""}
                </li>
              ))}
            </ul>
          </Alert>
        )
      ) : null}
    </Card>
  );
}
