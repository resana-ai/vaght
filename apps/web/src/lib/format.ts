import { formatNumber, formatPercent, formatToman, type Locale, localizeDigits } from "@resana/ui/format";

export interface FormatOptions {
  /** The calendar of dates: Persian reads Jalali, English Gregorian unless the person chose otherwise. */
  cal?: "jalali" | "gregorian";
  /** The zone a date is shown in: the host's own (default Tehran). */
  tz?: string;
}

/**
 * One object with every display formatter for a locale (Persian digits, Toman) and a calendar and
 * zone: Jalali for Persian and Gregorian for English by default, each overridable by the host's
 * settings (spec §3 "تنظیمات": زبان و تقویم نمایش).
 */
export function formatter(locale: string, options: FormatOptions = {}) {
  const l: Locale = locale === "en" ? "en" : "fa";
  const cal = options.cal ?? (l === "fa" ? "jalali" : "gregorian");
  const tz = options.tz ?? "Asia/Tehran";
  const base = `${l === "fa" ? "fa-IR" : "en-US"}-u-ca-${cal === "jalali" ? "persian" : "gregory"}`;
  const at = (iso: string, style: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat(base, { ...style, timeZone: tz, hourCycle: "h23" }).format(new Date(iso));
  return {
    locale: l,
    number: (value: number) => formatNumber(value, l),
    percent: (ratio: number | null | undefined, digits = 0) => (ratio == null ? "—" : formatPercent(ratio, l, digits)),
    /** Rials (the API's integer money) → "۱۵٬۰۰۰٬۰۰۰ تومان". */
    money: (money: { amount: number } | number | null | undefined) =>
      money == null ? "—" : formatToman(typeof money === "number" ? money : money.amount, l),
    date: (iso: string | null | undefined) => (iso ? at(iso, { dateStyle: "medium" }) : "—"),
    dateTime: (iso: string | null | undefined) => (iso ? at(iso, { dateStyle: "medium", timeStyle: "short" }) : "—"),
    time: (iso: string | null | undefined) => (iso ? at(iso, { timeStyle: "short" }) : "—"),
    digits: (value: string | number) => localizeDigits(value, l),
    /** A short list on one line, with the comma of the language. */
    list: (items: readonly (string | null | undefined)[]) =>
      items.filter((item): item is string => Boolean(item)).join(l === "fa" ? "، " : ", "),
  };
}

export type Formatter = ReturnType<typeof formatter>;

/** A booking's time in the reader's language; the API's own text when it sent no start time. */
export function bookingTime(booking: { starts_at?: string | null; display?: unknown }, f: Formatter): string {
  return booking.starts_at ? f.dateTime(booking.starts_at) : String(booking.display ?? "—");
}
