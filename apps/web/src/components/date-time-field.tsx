"use client";

import { DatePicker } from "@resana/ui/date-picker";
import { localizeDigits } from "@resana/ui/format";
import { NativeSelect } from "@resana/ui/select";
import { Clock3 } from "lucide-react";
import { useLocale } from "next-intl";
import { useId, useState } from "react";

interface Wiring {
  id?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
  "aria-required"?: boolean;
}

const two = (n: number) => String(n).padStart(2, "0");
const hours = Array.from({ length: 24 }, (_, i) => two(i));
const steps = Array.from({ length: 12 }, (_, i) => two(i * 5));

function Time({
  value,
  onChange,
  optional,
  id,
  ...aria
}: Wiring & { value: string; onChange: (value: string) => void; optional?: boolean }) {
  const locale = useLocale() === "fa" ? "fa" : "en";
  const [hour = "", minute = "00"] = value ? value.split(":") : [];
  // a time kept earlier may lie between two steps
  const minutes = steps.includes(minute) ? steps : [...steps, minute].sort();
  return (
    <span dir="ltr" className="flex items-center gap-1.5">
      <Clock3 aria-hidden className="size-4 shrink-0 text-muted" />
      <NativeSelect
        {...aria}
        id={id}
        className="tabular"
        aria-label={id ? undefined : locale === "fa" ? "ساعت" : "Hour"}
        value={hour}
        onChange={(e) => onChange(e.target.value ? `${e.target.value}:${minute}` : "")}
      >
        {optional || !hour ? <option value="">--</option> : null}
        {hours.map((h) => (
          <option key={h} value={h}>
            {localizeDigits(h, locale)}
          </option>
        ))}
      </NativeSelect>
      <span aria-hidden>:</span>
      <NativeSelect
        className="tabular"
        aria-label={locale === "fa" ? "دقیقه" : "Minute"}
        value={minute}
        disabled={!hour}
        onChange={(e) => onChange(`${hour}:${e.target.value}`)}
      >
        {minutes.map((m) => (
          <option key={m} value={m}>
            {localizeDigits(m, locale)}
          </option>
        ))}
      </NativeSelect>
    </span>
  );
}

/** A time of day, `HH:MM`, in the person's own digits. Uncontrolled in a form (`name`) or controlled. */
export function TimeField({
  name,
  defaultValue = "",
  value,
  onChange,
  optional,
  ...wiring
}: Wiring & {
  name?: string;
  defaultValue?: string;
  value?: string;
  onChange?: (value: string) => void;
  optional?: boolean;
}) {
  const [own, setOwn] = useState(defaultValue.slice(0, 5));
  const current = value ?? own;
  return (
    <span className="block">
      <Time
        {...wiring}
        value={current}
        optional={optional}
        onChange={(next) => {
          setOwn(next);
          onChange?.(next);
        }}
      />
      {name ? <input type="hidden" name={name} value={current} /> : null}
    </span>
  );
}

/** A Jalali date with a time: the form gets the wall-clock value `YYYY-MM-DDTHH:MM`, without a zone. */
export function DateTimeField({
  name,
  defaultValue = "",
  value,
  onChange,
  required,
  min,
  id,
  // a button may not carry aria-required; the hidden input below asks for the value
  "aria-required": _asked,
  ...aria
}: Wiring & {
  name?: string;
  defaultValue?: string;
  value?: string;
  onChange?: (value: string) => void;
  required?: boolean;
  min?: string;
}) {
  const own = useId();
  const button = id ?? own;
  const start = (value ?? defaultValue).slice(0, 16);
  const [date, setDate] = useState<string | null>(start.slice(0, 10) || null);
  const [time, setTime] = useState(start.slice(11) || "09:00");
  const joined = date ? `${date}T${time || "09:00"}` : "";
  const change = (day: string | null, at: string) => {
    setDate(day);
    setTime(at);
    onChange?.(day ? `${day}T${at || "09:00"}` : "");
  };
  return (
    <span className="relative flex flex-wrap items-center gap-2">
      <DatePicker
        {...aria}
        id={button}
        value={date}
        min={min}
        clearable={!required}
        className="min-w-40 flex-1"
        onChange={(day) => change(day, time)}
      />
      <Time value={time} onChange={(at) => change(date, at)} />
      {/* carries the value and lets the browser say when it is missing; the date button gets the focus */}
      <input
        className="sr-only bottom-0"
        name={name}
        value={joined}
        required={required}
        tabIndex={-1}
        aria-hidden
        onChange={() => undefined}
        onFocus={() => document.getElementById(button)?.focus()}
      />
    </span>
  );
}
