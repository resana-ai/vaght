"use client";
import { CalendarClock, FileDown } from "lucide-react";
import { useState } from "react";
import { jalaliToIso, jalaliMonthLength } from "@resana/ui/jalali";
import { TimeField } from "@/components/date-time-field";

const zones = [
  "Asia/Tehran",
  "Asia/Dubai",
  "Europe/Istanbul",
  "Europe/Berlin",
  "Europe/London",
  "America/Toronto",
  "America/Los_Angeles",
  "Asia/Kolkata",
];
function utc(date: Date) {
  return date
    .toISOString()
    .replace(/[-:]/g, "")
    .replace(/\.\d+Z$/, "Z");
}
export function calendarEntry(start: Date, minutes: number, issuedAt = new Date()) {
  return [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Resana//Vaght//EN",
    "BEGIN:VEVENT",
    "UID:" + utc(start) + "-" + minutes + "@vaght.resana.ai",
    "DTSTAMP:" + utc(issuedAt),
    "DTSTART:" + utc(start),
    "DTEND:" + utc(new Date(start.getTime() + minutes * 60000)),
    "SUMMARY:Interview / مصاحبه",
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ].join("\r\n");
}
export function MeetingPlanner({
  fa,
  year,
  closed,
  published,
  issuedAt,
}: {
  fa: boolean;
  year: number;
  closed: string[];
  published: boolean;
  issuedAt: string;
}) {
  const [month, setMonth] = useState(1);
  const [day, setDay] = useState(1);
  const [hour, setHour] = useState("10:00");
  const [duration, setDuration] = useState(30);
  const [zone, setZone] = useState("Europe/Berlin");
  const n = (v: number) => v.toLocaleString(fa ? "fa-IR" : "en", { useGrouping: false });
  const iso = jalaliToIso(year, month, day);
  const base = new Date(iso + "T" + hour + "Z");
  const parts = (date: Date) =>
    Object.fromEntries(
      new Intl.DateTimeFormat("en-GB", {
        timeZone: "Asia/Tehran",
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      })
        .formatToParts(date)
        .map((x) => [x.type, x.value]),
    );
  let instant: Date | null = null;
  if (Number.isFinite(base.getTime())) {
    const local = parts(base);
    const shadow = new Date(
      local.year + "-" + local.month + "-" + local.day + "T" + local.hour + ":" + local.minute + "Z",
    );
    instant = new Date(base.getTime() * 2 - shadow.getTime());
  }
  function display(timeZone: string) {
    if (!instant) return "—";
    return new Intl.DateTimeFormat(fa ? "fa-IR" : "en-GB", {
      timeZone,
      weekday: "short",
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    }).format(instant);
  }
  return (
    <section className="workbench">
      <header>
        <CalendarClock aria-hidden />
        <div>
          <h2>{fa ? "هماهنگی ساعت مصاحبه" : "Interview time converter"}</h2>
          <p>
            {fa
              ? "روز شمسی و ساعت تهران را انتخاب کنید. خروجی تقویم فقط یک یادآور شخصی است."
              : "Choose a Jalali date and Tehran time. The calendar file is a personal reminder only."}
          </p>
        </div>
      </header>
      <div className="wb-row">
        <label>
          {fa ? "ماه" : "Month"}
          <select
            value={month}
            onChange={(e) => {
              const m = Number(e.target.value);
              setMonth(m);
              setDay(Math.min(day, jalaliMonthLength(year, m)));
            }}
          >
            {Array.from({ length: 12 }, (_, i) => (
              <option key={i} value={i + 1}>
                {n(i + 1)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {fa ? "روز" : "Day"}
          <select value={day} onChange={(e) => setDay(Number(e.target.value))}>
            {Array.from({ length: jalaliMonthLength(year, month) }, (_, i) => (
              <option key={i} value={i + 1}>
                {n(i + 1)}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor="planner-time">
          {fa ? "ساعت تهران" : "Tehran time"}
          <TimeField id="planner-time" value={hour} onChange={setHour} />
        </label>
        <label>
          {fa ? "دقیقه" : "Minutes"}
          <select value={duration} onChange={(e) => setDuration(Number(e.target.value))}>
            {[15, 30, 45, 60, 90].map((m) => (
              <option value={m} key={m}>
                {n(m)}
              </option>
            ))}
          </select>
        </label>
        <label className="grow">
          {fa ? "منطقهٔ زمانی مهمان" : "Guest time zone"}
          <select dir="ltr" value={zone} onChange={(e) => setZone(e.target.value)}>
            {zones.map((z) => (
              <option key={z}>{z}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="wb-stats" aria-live="polite">
        <span>
          {fa ? "تهران" : "Tehran"}
          <b>{display("Asia/Tehran")}</b>
        </span>
        <span>
          {zone}
          <b>{display(zone)}</b>
        </span>
      </div>
      <div className="wb-row">
        <p className="grow">
          {iso} ·{" "}
          {closed.includes(iso)
            ? fa
              ? "در فهرست تعطیلی‌ها"
              : "Listed closure"
            : !published
              ? fa
                ? "تقویم هنوز منتشر نشده"
                : "Holiday list unpublished"
              : fa
                ? "تعطیلی ثبت نشده"
                : "No listed closure"}
        </p>
        {instant ? (
          <a
            href={
              "data:text/calendar;charset=utf-8," +
              encodeURIComponent(calendarEntry(instant, duration, new Date(issuedAt)))
            }
            download="vaght-interview.ics"
          >
            <FileDown aria-hidden />
            {fa ? "ذخیره در تقویم" : "Save to calendar"}
          </a>
        ) : null}
      </div>
    </section>
  );
}
