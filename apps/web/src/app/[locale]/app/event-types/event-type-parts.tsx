"use client";

import { Button } from "@resana/ui/button";
import { CheckboxField } from "@resana/ui/checkbox";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { NativeSelect } from "@resana/ui/select";
import {
  AlignLeft,
  ArrowDown,
  ArrowUp,
  CircleDot,
  Link2,
  ListChecks,
  MapPin,
  Phone,
  Plus,
  TextCursorInput,
  Trash2,
  X,
} from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";
import { IntegrationMark } from "@/components/integration-mark";
import { useFieldError } from "@/components/action-form";
import { digits } from "@/lib/cal";
import { latin } from "@/lib/form";
import { availability, locationKinds, type MeetingAccess, type Place } from "@/lib/meeting-locations";
import type { LocationOption, Question } from "@/lib/types";

const PRESETS = [15, 30, 45, 60, 90];
const MOST_LENGTHS = 4;
const MOST_QUESTIONS = 10;

/** The lengths a guest may choose: ready-made ones and any other between 5 and 480 minutes. */
export function DurationField({ initial }: { initial: number[] }) {
  const t = useTranslations("eventTypes");
  const lang = useLocale() === "en" ? "en" : "fa";
  const [chosen, setChosen] = useState(initial);
  const [other, setOther] = useState("");
  const [problem, setProblem] = useState<string>();
  const label = useId();
  const inputId = useId();
  const noteId = useId();
  const custom = useRef<HTMLInputElement>(null);
  const refused = useFieldError("durations");
  const shown = [...new Set([...PRESETS, ...chosen])].sort((a, b) => a - b);
  const toggle = (n: number) => {
    setProblem(undefined);
    if (chosen.includes(n)) {
      if (chosen.length === 1) return setProblem(t("lengthOne"));
      if (!PRESETS.includes(n)) custom.current?.focus();
      return setChosen(chosen.filter((c) => c !== n));
    }
    if (chosen.length >= MOST_LENGTHS) return setProblem(t("lengthMost", { n: MOST_LENGTHS }));
    setChosen([...chosen, n].sort((a, b) => a - b));
  };
  const add = () => {
    custom.current?.focus();
    const minutes = latin(other).trim();
    const n = Number(minutes);
    if (!/^\d+$/.test(minutes) || n < 5 || n > 480) return setProblem(t("lengthRange"));
    if (!chosen.includes(n)) {
      if (chosen.length >= MOST_LENGTHS) return setProblem(t("lengthMost", { n: MOST_LENGTHS }));
      toggle(n);
    }
    setProblem(undefined);
    setOther("");
  };
  return (
    <div role="group" aria-labelledby={label} className="grid gap-2">
      <span id={label} className="text-sm font-medium">
        {t("durations")}
      </span>
      <input type="hidden" name="durations" value={chosen.join(",")} />
      <div className="flex flex-wrap items-center gap-2">
        {shown.map((n) => (
          <Button
            key={n}
            type="button"
            size="sm"
            className="min-h-11"
            variant={chosen.includes(n) ? "primary" : "outline"}
            aria-pressed={chosen.includes(n)}
            onClick={() => toggle(n)}
          >
            {digits(n, lang)} {t("min")}
          </Button>
        ))}
      </div>
      <label htmlFor={inputId} className="text-sm font-medium">
        {t("lengthOther")}
      </label>
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2">
        <Input
          ref={custom}
          id={inputId}
          aria-describedby={noteId}
          aria-invalid={!!(problem || refused)}
          placeholder={digits(25, lang)}
          inputMode="numeric"
          enterKeyHint="done"
          className="h-11"
          value={other}
          onChange={(e) => {
            setProblem(undefined);
            setOther(e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Escape" && other) {
              e.preventDefault();
              e.stopPropagation();
              setOther("");
              setProblem(undefined);
              return;
            }
            if (e.key !== "Enter") return;
            e.preventDefault();
            add();
          }}
        />
        <Button type="button" className="min-h-11" variant="outline" onClick={add} disabled={!other.trim()}>
          <Plus aria-hidden /> {t("lengthAdd")}
        </Button>
      </div>
      <p
        id={noteId}
        role={problem || refused ? "alert" : undefined}
        className={`text-xs ${problem || refused ? "text-danger-fg" : "text-muted"}`}
      >
        {problem ?? refused ?? t("durationsHint")}
      </p>
    </div>
  );
}

const UNITS = { minutes: 1, hours: 60, days: 1440 } as const;
type Unit = keyof typeof UNITS;

/** A span with its unit, so that 30 minutes stays 30 minutes when the form is saved. */
export function SpanField({
  name,
  label,
  hint,
  minutes,
}: {
  name: string;
  label: string;
  hint?: string;
  minutes: number;
}) {
  const t = useTranslations("eventTypes");
  const unit: Unit = minutes && minutes % 1440 === 0 ? "days" : minutes % 60 === 0 ? "hours" : "minutes";
  return (
    <Field label={label} hint={hint} error={useFieldError(name)}>
      <SpanInputs
        name={name}
        label={label}
        value={minutes / UNITS[unit]}
        unit={unit}
        units={(["minutes", "hours", "days"] as const).map((u) => [u, t(`units.${u}`)])}
      />
    </Field>
  );
}

function SpanInputs({
  name,
  label,
  value,
  unit,
  units,
  ...field
}: {
  name: string;
  label: string;
  value: number;
  unit: Unit;
  units: [Unit, string][];
  id?: string;
}) {
  return (
    <div className="flex gap-2">
      <Input
        {...field}
        name={`${name}_value`}
        inputMode="numeric"
        ltr
        required
        defaultValue={String(value)}
        className="min-w-0 flex-1"
      />
      <NativeSelect
        name={`${name}_unit`}
        aria-label={`${label} (${units.map((u) => u[1]).join(" / ")})`}
        defaultValue={unit}
        className="w-28"
      >
        {units.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </NativeSelect>
    </div>
  );
}

const TYPES = [
  ["text", TextCursorInput],
  ["long_text", AlignLeft],
  ["choice", CircleDot],
  ["multi_choice", ListChecks],
  ["phone", Phone],
  ["link", Link2],
] as const;
const hasOptions = (type: Question["type"]) => type === "choice" || type === "multi_choice";

function freeId(taken: string[]): string {
  // A previous edit may have deleted q2. Its answers still belong to q2.
  // Use a new key across edit sessions, even when the old list is empty.
  let id: string;
  do {
    const bytes = crypto.getRandomValues(new Uint8Array(12));
    id = "q_" + Array.from(bytes, (x) => x.toString(16).padStart(2, "0")).join("");
  } while (taken.includes(id));
  return id;
}

/** The questions guests answer. An id never changes, so old answers keep their question. */
export function QuestionBuilder({ initial }: { initial: Question[] }) {
  const t = useTranslations("eventTypes");
  const lang = useLocale() === "en" ? "en" : "fa";
  const [items, setItems] = useState(initial);
  const [used, setUsed] = useState(initial.map((q) => q.id));
  const [option, setOption] = useState<Record<string, string>>({});
  const change = (id: string, patch: Partial<Question>) =>
    setItems((all) => all.map((q) => (q.id === id ? { ...q, ...patch } : q)));
  const move = (from: number, to: number) => {
    const next = [...items];
    next.splice(to, 0, ...next.splice(from, 1));
    setItems(next);
  };
  const addOption = (q: Question) => {
    const value = (option[q.id] ?? "").trim();
    if (value && !q.options.includes(value) && q.options.length < 20) change(q.id, { options: [...q.options, value] });
    setOption({ ...option, [q.id]: "" });
  };
  return (
    <fieldset className="grid min-w-0 gap-3 border-y border-line py-5">
      <legend className="pe-2 font-semibold">{t("questions")}</legend>
      <p className="text-sm text-muted">{t("questionsHint")}</p>
      <input type="hidden" name="questions" value={JSON.stringify(items)} />
      {items.length ? (
        <ol className="grid gap-3">
          {items.map((q, i) => {
            const Icon = TYPES.find(([type]) => type === q.type)?.[1] ?? TextCursorInput;
            const short = hasOptions(q.type) && q.options.length < 2;
            return (
              <li
                key={q.id}
                className="grid gap-3 rounded-card border border-line p-4"
                aria-label={`${t("question")} ${digits(i + 1, lang)}`}
              >
                <div className="flex items-center gap-1">
                  <Icon size={16} aria-hidden className="text-muted" />
                  <span className="me-auto text-sm font-medium">
                    {t("question")} {digits(i + 1, lang)}
                  </span>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("moveUp")}
                    disabled={i === 0}
                    onClick={() => move(i, i - 1)}
                  >
                    <ArrowUp aria-hidden />
                  </Button>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("moveDown")}
                    disabled={i === items.length - 1}
                    onClick={() => move(i, i + 1)}
                  >
                    <ArrowDown aria-hidden />
                  </Button>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("removeQuestion")}
                    onClick={() => setItems(items.filter((x) => x.id !== q.id))}
                  >
                    <Trash2 aria-hidden />
                  </Button>
                </div>
                <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
                  <Field label={t("questionText")} required>
                    <Input
                      required
                      maxLength={200}
                      value={q.label_fa}
                      onChange={(e) => change(q.id, { label_fa: e.target.value })}
                    />
                  </Field>
                  <Field label={t("answerType")}>
                    <NativeSelect
                      value={q.type}
                      onChange={(e) => {
                        const type = e.target.value as Question["type"];
                        change(q.id, { type, options: hasOptions(type) ? q.options : [] });
                      }}
                    >
                      {TYPES.map(([type]) => (
                        <option key={type} value={type}>
                          {t(`answerTypes.${type}`)}
                        </option>
                      ))}
                    </NativeSelect>
                  </Field>
                  <Field label={t("questionEnglish")} optional className="sm:col-span-2">
                    <Input
                      dir="ltr"
                      maxLength={200}
                      value={q.label_en ?? ""}
                      onChange={(e) => change(q.id, { label_en: e.target.value })}
                    />
                  </Field>
                </div>
                {hasOptions(q.type) ? (
                  <div className="grid gap-2">
                    <div className="flex flex-wrap gap-2">
                      {q.options.map((o) => (
                        <span
                          key={o}
                          className="inline-flex items-center gap-1 rounded-control bg-surface-2 px-2 py-1 text-sm"
                        >
                          {o}
                          <button
                            type="button"
                            aria-label={t("removeOption", { option: o })}
                            onClick={() => change(q.id, { options: q.options.filter((x) => x !== o) })}
                          >
                            <X size={14} aria-hidden />
                          </button>
                        </span>
                      ))}
                    </div>
                    <div className="flex gap-2">
                      <Field label={t("optionNew")} className="flex-1" error={short ? t("optionsTwo") : undefined}>
                        <Input
                          maxLength={100}
                          required={short && !(option[q.id] ?? "")}
                          value={option[q.id] ?? ""}
                          onChange={(e) => setOption({ ...option, [q.id]: e.target.value })}
                          onKeyDown={(e) => {
                            if (e.key !== "Enter") return;
                            e.preventDefault();
                            addOption(q);
                          }}
                        />
                      </Field>
                      <Button type="button" variant="outline" className="mt-7" onClick={() => addOption(q)}>
                        <Plus aria-hidden /> {t("optionAdd")}
                      </Button>
                    </div>
                  </div>
                ) : null}
                <CheckboxField
                  label={t("mustAnswer")}
                  checked={q.required}
                  onCheckedChange={(on) => change(q.id, { required: on === true })}
                />
              </li>
            );
          })}
        </ol>
      ) : null}
      <div>
        <Button
          type="button"
          variant="outline"
          disabled={items.length >= MOST_QUESTIONS}
          onClick={() => {
            const id = freeId(used);
            setUsed([...used, id]);
            setItems([...items, { id, label_fa: "", label_en: null, type: "text", required: false, options: [] }]);
          }}
        >
          <Plus aria-hidden /> {t("addQuestion")}
        </Button>
        {items.length >= MOST_QUESTIONS ? (
          <p className="mt-1 text-xs text-muted">{t("questionsMost", { n: MOST_QUESTIONS })}</p>
        ) : null}
      </div>
    </fieldset>
  );
}

const needsLink = (kind: Place) => kind === "zoom" || kind === "teams";

type PlaceRow = { id: number; current: LocationOption; drafts: Partial<Record<Place, LocationOption>> };

/** Up to two more places: the guest chooses one of them when booking. */
export function ExtraPlaces({
  initial,
  main,
  access,
}: {
  initial: LocationOption[];
  main: Place;
  access: MeetingAccess;
}) {
  const t = useTranslations("eventTypes");
  const nextId = useRef(initial.length);
  const [rows, setRows] = useState<PlaceRow[]>(() =>
    initial.slice(1).map((current, id) => ({ id, current, drafts: {} })),
  );
  const items = rows.map((row) => row.current);
  const taken = [main, ...items.map((i) => i.kind)];
  // Guests choose by kind. Additional selectors already exclude taken kinds,
  // but changing the primary place can still collide with one of them.
  const existingCount = initial.filter((place) => place.kind === main).length;
  const newDuplicate = taken.filter((kind) => kind === main).length > Math.max(1, existingCount);
  const free = locationKinds.filter((k) => !taken.includes(k) && availability(k, access) === "ready");
  const change = (at: number, patch: Partial<LocationOption>) =>
    setRows((all) =>
      all.map((row, i) => {
        if (i !== at) return row;
        const { current, drafts } = row;
        if (!patch.kind) return { ...row, current: { ...current, ...patch } };
        return {
          id: row.id,
          current: drafts[patch.kind] ?? { kind: patch.kind },
          drafts: { ...drafts, [current.kind]: current },
        };
      }),
    );
  return (
    <div className="grid gap-3">
      <input type="hidden" name="more_locations" value={JSON.stringify(items)} />
      {rows.map(({ current: item, id }, i) => (
        <div
          key={id}
          className="grid items-end gap-3 rounded-card border border-line p-4 sm:grid-cols-[12rem_minmax(0,1fr)_auto]"
        >
          <Field
            label={t("placeKind")}
            error={item.kind === main && newDuplicate ? t("placeTwice") : undefined}
            hint={item.kind === main && !newDuplicate ? t("placeTwice") : undefined}
          >
            <NativeSelect
              value={item.kind}
              ref={(node) => node?.setCustomValidity(item.kind === main && newDuplicate ? t("placeTwice") : "")}
              onChange={(e) => change(i, { kind: e.target.value as Place })}
            >
              {[item.kind, ...free].map((k) => (
                <option key={k} value={k}>
                  {t(`kinds.${k}`)}
                </option>
              ))}
            </NativeSelect>
          </Field>
          {needsLink(item.kind) ? (
            <Field label={t("joinAddress")} required>
              <Input
                type="url"
                ltr
                required
                maxLength={500}
                value={item.url ?? ""}
                onChange={(e) => change(i, { url: e.target.value })}
              />
            </Field>
          ) : item.kind === "in_person" || item.kind === "custom" ? (
            <div className="grid min-w-0 gap-3">
              <Field label={t("address")} required={!item.url}>
                <Input
                  required={!item.url}
                  maxLength={300}
                  value={item.address ?? ""}
                  onChange={(e) => change(i, { address: e.target.value })}
                />
              </Field>
              <Field label={t("link")} optional>
                <Input
                  type="url"
                  ltr
                  maxLength={500}
                  value={item.url ?? ""}
                  onChange={(e) => change(i, { url: e.target.value })}
                />
              </Field>
              <Field label={t("mapLink")} optional>
                <Input
                  type="url"
                  ltr
                  maxLength={300}
                  value={item.map_url ?? ""}
                  onChange={(e) => change(i, { map_url: e.target.value })}
                />
              </Field>
            </div>
          ) : item.kind === "phone" ? (
            <Field label={t("caller")}>
              <NativeSelect
                value={item.phone_by ?? "host"}
                onChange={(e) => change(i, { phone_by: e.target.value as "host" | "guest" })}
              >
                <option value="host">{t("hostCalls")}</option>
                <option value="guest">{t("guestCalls")}</option>
              </NativeSelect>
            </Field>
          ) : (
            <p className="flex items-center gap-2 pb-2 text-sm text-muted">
              <IntegrationMark provider={item.kind} fallback={<MapPin size={16} aria-hidden />} /> {t("automaticRoom")}
            </p>
          )}
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={t("removePlace")}
            onClick={() => setRows(rows.filter((_, at) => at !== i))}
          >
            <Trash2 aria-hidden />
          </Button>
          <Field label={t("placeLabel")} optional className="sm:col-span-2">
            <Input maxLength={80} value={item.label ?? ""} onChange={(e) => change(i, { label: e.target.value })} />
          </Field>
        </div>
      ))}
      {items.length < 2 && free.length ? (
        <div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setRows([...rows, { id: nextId.current++, current: { kind: free[0]! }, drafts: {} }])}
          >
            <Plus aria-hidden /> {t("addPlace")}
          </Button>
          <p className="mt-1 text-xs text-muted">{t("addPlaceHint")}</p>
        </div>
      ) : null}
    </div>
  );
}
