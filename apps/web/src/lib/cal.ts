import {
  isoToJalali,
  jalaliMonthLength,
  jalaliToIso,
  JALALI_MONTHS_EN,
  JALALI_MONTHS_FA,
  toGregorian,
} from "@resana/ui/jalali";
import { localizeDigits } from "@resana/ui/format";

/**
 * Calendar math for the booking pages: a month as weeks that start on Saturday, in the Jalali or
 * the Gregorian calendar, with the guest's own digits. Dates are ISO ``YYYY-MM-DD`` strings of the
 * *guest's* time zone; nothing here touches time zones or instants (the API owns those).
 */
export type Cal = "jalali" | "gregorian";
export type Lang = "fa" | "en";

export interface Cell {
  iso: string;
  day: number;
  inMonth: boolean;
}

const GREGORIAN_EN = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];
const GREGORIAN_FA = [
  "ژانویه",
  "فوریه",
  "مارس",
  "آوریل",
  "مه",
  "ژوئن",
  "ژوئیه",
  "اوت",
  "سپتامبر",
  "اکتبر",
  "نوامبر",
  "دسامبر",
];
export const WEEKDAYS: Record<Lang, string[]> = {
  fa: ["ش", "ی", "د", "س", "چ", "پ", "ج"],
  en: ["Sa", "Su", "Mo", "Tu", "We", "Th", "Fr"],
};

/** "1405-07" or "2026-10": year and month of the shown calendar. */
export function monthOf(cal: Cal, iso: string): string {
  if (cal === "jalali") {
    const j = isoToJalali(iso);
    return `${j.jy}-${String(j.jm).padStart(2, "0")}`;
  }
  return iso.slice(0, 7);
}

export function shiftMonth(month: string, delta: number): string {
  const [y, m] = month.split("-").map(Number) as [number, number];
  const index = y * 12 + (m - 1) + delta;
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`;
}

function isoOf(y: number, m: number, d: number): string {
  return `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function addDays(iso: string, days: number): string {
  const date = new Date(`${iso}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** Saturday = 0 … Friday = 6. */
export function weekdayOf(iso: string): number {
  return (new Date(`${iso}T00:00:00Z`).getUTCDay() + 1) % 7;
}

/** First and last Gregorian dates of a month of the chosen calendar. */
export function monthBounds(cal: Cal, month: string): { first: string; last: string } {
  const [y, m] = month.split("-").map(Number) as [number, number];
  if (cal === "jalali") return { first: jalaliToIso(y, m, 1), last: jalaliToIso(y, m, jalaliMonthLength(y, m)) };
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return { first: isoOf(y, m, 1), last: isoOf(y, m, last) };
}

export function monthGrid(cal: Cal, month: string): Cell[][] {
  const { first, last } = monthBounds(cal, month);
  const start = addDays(first, -weekdayOf(first));
  const weeks: Cell[][] = [];
  for (let cursor = start; cursor <= last || weeks.length === 0; cursor = addDays(cursor, 7)) {
    const week: Cell[] = [];
    for (let i = 0; i < 7; i += 1) {
      const iso = addDays(cursor, i);
      const inMonth = iso >= first && iso <= last;
      const day = cal === "jalali" ? isoToJalali(iso).jd : Number(iso.slice(8, 10));
      week.push({ iso, day, inMonth });
    }
    weeks.push(week);
    if (addDays(cursor, 7) > last) break;
  }
  return weeks;
}

export function monthTitle(cal: Cal, month: string, lang: Lang): string {
  const [y, m] = month.split("-").map(Number) as [number, number];
  const names =
    cal === "jalali"
      ? lang === "fa"
        ? JALALI_MONTHS_FA
        : JALALI_MONTHS_EN
      : lang === "fa"
        ? GREGORIAN_FA
        : GREGORIAN_EN;
  return `${names[m - 1]} ${localizeDigits(y, lang).replace(/[٬,]/g, "")}`;
}

/** "چهارشنبه ۱۵ مهر" / "Wednesday 7 October" for a date of the guest's zone. */
export function dayTitle(cal: Cal, iso: string, lang: Lang): string {
  const names = {
    fa: ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه"],
    en: ["Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
  };
  const weekday = names[lang][weekdayOf(iso)];
  if (cal === "jalali") {
    const j = isoToJalali(iso);
    const month = (lang === "fa" ? JALALI_MONTHS_FA : JALALI_MONTHS_EN)[j.jm - 1];
    return `${weekday} ${localizeDigits(j.jd, lang)} ${month}`;
  }
  const [, m, d] = iso.split("-").map(Number) as [number, number, number];
  return `${weekday} ${localizeDigits(d, lang)} ${(lang === "fa" ? GREGORIAN_FA : GREGORIAN_EN)[m - 1]}`;
}

/** Today's date in a given time zone as ISO. */
export function todayIn(tz: string, now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(
    now,
  );
}

export function digits(value: string | number, lang: Lang): string {
  return localizeDigits(value, lang).replace(/٬/g, "");
}

/** A clock time in a zone's wall clock from an instant. */
export function clock(instant: string, tz: string, lang: Lang): string {
  return digits(
    new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(
      new Date(instant),
    ),
    lang,
  );
}

export { toGregorian };
