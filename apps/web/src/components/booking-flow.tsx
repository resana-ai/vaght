"use client";

import { IntegrationMark } from "@/components/integration-mark";
import { RoomAccess } from "@/components/room-access";
import { PhoneCall } from "@/components/phone-call";
import { isSharedRoom, isVideo } from "@/lib/meeting-locations";
import { MeetAccess } from "@/components/meet-access";
import { calendarDraft } from "@/lib/google-calendar";

import { Alert } from "@resana/ui/alert";
import { Badge } from "@resana/ui/badge";
import { Button } from "@resana/ui/button";
import { CheckboxField } from "@resana/ui/checkbox";
import { Field } from "@resana/ui/field";
import { Input, Textarea } from "@resana/ui/input";
import { NativeSelect } from "@resana/ui/select";
import {
  ArrowLeft,
  CalendarPlus,
  ChevronLeft,
  ChevronRight,
  Clock,
  Globe,
  MapPin,
  MessageSquareText,
  RefreshCw,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import {
  type Cal,
  clock,
  dayTitle,
  digits,
  type Lang,
  monthBounds,
  monthGrid,
  monthOf,
  monthTitle,
  shiftMonth,
  todayIn,
  WEEKDAYS,
} from "@/lib/cal";
import { solveChallenge } from "@/lib/pow";
import type { DayInfo, PublicEventType, Slot } from "@/lib/types";

/**
 * The guest's three steps: pick a day and a time (in their own zone and calendar), fill the form,
 * see the confirmation. Light on purpose: a plain client component over native controls, no
 * third-party scripts or fonts, so it opens on a weak network (spec §3 "شبکه‌ی ضعیف").
 * The same component picks a new time for a reschedule (`mode="reschedule"`) and a candidate's
 * one-time link (`link`).
 */
export interface BookingFlowProps {
  eventType: PublicEventType;
  lang: Lang;
  mode?: "book" | "reschedule";
  /** A one-time link: its token (times of the panel and the held ones are offered). */
  linkToken?: string;
  prefillName?: string;
  holds?: { id: string; start: string; end: string }[];
  /** A reschedule: the manage token of the booking being moved. */
  manageToken?: string;
  initialZone?: string;
  initialCalendar?: Cal;
  embed?: boolean;
  /** Alternatives the host proposed (sudden closure): shown first. */
  proposed?: string[];
}

interface Created {
  id: string;
  status: string;
  start: string;
  end: string;
  guest_time_zone?: string;
  host_time_zone?: string;
  display: {
    guest: string;
    host: string;
    both: string;
    host_guest_calendar?: string;
  };
  location: {
    kind: string;
    phone_by?: "host" | "guest" | null;
    url?: string;
    address?: string;
    map_url?: string;
    label?: string;
  };
  manage_url: string;
  calendar_write?: string;
}

const COMMON_ZONES = [
  "Asia/Tehran",
  "Europe/Berlin",
  "Europe/London",
  "Europe/Istanbul",
  "Asia/Dubai",
  "America/Toronto",
  "America/New_York",
  "America/Los_Angeles",
  "Australia/Sydney",
  "UTC",
];

async function api<T>(path: string, init: RequestInit = {}): Promise<{ status: number; body: T }> {
  try {
    const response = await fetch(`/api/v/${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init.headers as Record<string, string>),
      },
    });
    const body: unknown = await response.json();
    if (body && typeof body === "object") return { status: response.status, body: body as T };
  } catch {
    // An interrupted request or an unreadable response does not confirm a change.
  }
  return { status: 0, body: {} as T };
}

const quiet = () => () => {};

function remembered(key: string): string | null {
  try {
    return localStorage.getItem(`vaght:${key}`);
  } catch {
    return null;
  }
}

function remember(key: string, value: string) {
  try {
    localStorage.setItem(`vaght:${key}`, value);
  } catch {
    /* private mode: the choice just is not kept */
  }
}

export function BookingFlow({
  eventType,
  lang,
  mode = "book",
  linkToken,
  prefillName,
  holds = [],
  manageToken,
  initialZone,
  initialCalendar,
  embed,
  proposed = [],
}: BookingFlowProps) {
  const t = useTranslations("book");
  const common = useTranslations("common");
  const errors = useTranslations("errors");
  const hostTz = eventType.time_zone;
  // the guest zone is only known in the browser: the server renders the host zone and the browser
  // snapshot takes over (unless the guest chose another earlier), so the markup matches on hydration
  const detected = useSyncExternalStore(
    quiet,
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || hostTz,
    () => hostTz,
  );
  const savedTz = useSyncExternalStore(
    quiet,
    () => {
      const saved = remembered("tz");
      if (!saved) return null;
      try {
        new Intl.DateTimeFormat("en", { timeZone: saved });
        return saved;
      } catch {
        return null;
      }
    },
    () => null,
  );
  const savedCal = useSyncExternalStore(
    quiet,
    () => {
      const value = remembered("cal");
      return value === "gregorian" || value === "jalali" ? value : null;
    },
    () => null,
  );
  const [chosen, setChosen] = useState<{
    tz?: string;
    cal?: Cal;
    month?: string;
  }>({});
  const tz = chosen.tz ?? initialZone ?? savedTz ?? detected;
  const setTz = (value: string) => setChosen((c) => ({ ...c, tz: value }));
  const cal: Cal =
    chosen.cal ?? initialCalendar ?? savedCal ?? (detected === "Asia/Tehran" || lang === "fa" ? "jalali" : "gregorian");
  const setCal = (value: Cal) => setChosen((c) => ({ ...c, cal: value }));
  const [duration, setDuration] = useState(eventType.durations[0] ?? 30);
  const month = chosen.month ?? monthOf(cal, todayIn(tz));
  const setMonth = (value: string) => setChosen((c) => ({ ...c, month: value }));
  const [days, setDays] = useState<DayInfo[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [day, setDay] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [slots, setSlots] = useState<Slot[]>([]);
  const [stale, setStale] = useState(false);
  const [loadedKey, setLoadedKey] = useState("");
  const [daysFailed, setDaysFailed] = useState(false);
  const [loadedSlots, setLoadedSlots] = useState("");
  const [slotsFailed, setSlotsFailed] = useState(false);
  const [picked, setPicked] = useState<Slot | null>(null);
  const [reservation, setReservation] = useState<{
    id: string;
    until: number;
  } | null>(null);
  const [step, setStep] = useState<"pick" | "form" | "done">("pick");
  const [created, setCreated] = useState<Created | null>(null);
  const [error, setError] = useState<{
    title: string;
    alternatives?: string[];
    fields?: Record<string, string>;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [otp, setOtp] = useState<{
    id?: string;
    token?: string;
    masked?: string;
    sending?: boolean;
  }>({});
  const [form, setForm] = useState({
    name: prefillName ?? "",
    phone: "",
    email: "",
    website: "",
    channels: [] as string[],
    location: eventType.locations[0]?.kind ?? "",
  });
  const [answers, setAnswers] = useState<Record<string, string | string[]>>({});
  const idem = useRef<string>("");
  const choosing = useRef(false);
  const codeRequest = useRef(0);
  const [expiredStart, setExpiredStart] = useState<string | null>(null);
  const linkQuery = linkToken ? `&link=${linkToken}` : "";
  const bounds = useMemo(() => monthBounds(cal, month), [cal, month]);
  const today = todayIn(tz);
  const grid = useMemo(() => monthGrid(cal, month), [cal, month]);
  const dayMap = useMemo(() => new Map(days.map((d) => [d.date, d])), [days]);
  const zones = useMemo(() => Array.from(new Set([detected, hostTz, tz, ...COMMON_ZONES])), [detected, hostTz, tz]);

  // days of the month with free times
  const daysKey = `${refresh}|${eventType.id}|${month}|${tz}|${cal}|${duration}|${linkQuery}`;
  const loading = loadedKey !== daysKey;
  const slotsKey = daysKey + "|" + day;
  const loadingSlots = loadedSlots !== slotsKey;
  useEffect(() => {
    let cancelled = false;
    void api<{ days: DayInfo[]; next_available: string | null }>(
      `event-types/${eventType.id}/days?month=${month}&tz=${encodeURIComponent(tz)}&cal=${cal}&duration_min=${duration}${linkQuery}`,
    ).then(({ status, body }) => {
      if (cancelled) return;
      const ok = status === 200 && Array.isArray(body.days);
      setDaysFailed(!ok);
      setDays(ok ? body.days : []);
      setNext(ok ? body.next_available : null);
      setLoadedKey(daysKey);
    });
    return () => {
      cancelled = true;
    };
  }, [eventType.id, month, tz, cal, duration, linkQuery, daysKey]);

  // the times of the chosen day
  useEffect(() => {
    if (!day) return;
    let cancelled = false;
    void api<{ days: { date: string; slots: Slot[] }[]; stale: boolean }>(
      `event-types/${eventType.id}/slots?from=${day}&to=${day}&tz=${encodeURIComponent(tz)}&cal=${cal}&duration_min=${duration}${linkQuery}`,
    ).then(({ status, body }) => {
      if (cancelled) return;
      const ok = status === 200 && Array.isArray(body.days);
      setSlotsFailed(!ok);
      setSlots(ok ? (body.days.find((d) => d.date === day)?.slots ?? []) : []);
      setStale(ok && body.stale);
      setLoadedSlots(slotsKey);
    });
    return () => {
      cancelled = true;
    };
  }, [eventType.id, day, tz, cal, duration, linkQuery, slotsKey]);

  useEffect(() => {
    if (!expiredStart || step !== "pick") return;
    let active = true;
    const date = new Date(expiredStart);
    const first = todayIn(tz, date);
    date.setUTCDate(date.getUTCDate() + 14);
    const last = todayIn(tz, date);
    void api<{ days: { slots: Slot[] }[] }>(
      `event-types/${eventType.id}/slots?from=${first}&to=${last}&tz=${encodeURIComponent(tz)}&cal=${cal}&duration_min=${duration}${linkQuery}`,
    )
      .then(({ status, body }) => {
        if (!active || status !== 200) return;
        const alternatives = body.days
          .flatMap((d) => d.slots)
          .filter((s) => Date.parse(s.start) > Date.parse(expiredStart))
          .slice(0, 3)
          .map((s) => s.start);
        setError((prev) => (prev ? { ...prev, alternatives } : prev));
      })
      .catch(() => {
        /* The calendar still lets the visitor choose a day manually. */
      });
    return () => {
      active = false;
    };
  }, [expiredStart, cal, tz, duration, eventType.id, step, linkQuery]);

  useEffect(() => {
    if (!reservation) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [reservation]);
  const secondsLeft = reservation ? Math.max(0, Math.round((reservation.until - now) / 1000)) : 0;

  useEffect(() => {
    if (!reservation || step !== "form" || busy) return;
    const timer = setTimeout(
      () => {
        setError({ title: t("reservationExpired") });
        setExpiredStart(picked?.start ?? null);
        setRefresh((v) => v + 1);
        setStep("pick");
        setPicked(null);
        setReservation(null);
      },
      Math.max(0, reservation.until - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [reservation, step, picked, busy, t]);

  const sameZone = tz === hostTz;

  const choose = useCallback(
    async (slot: Slot) => {
      if (choosing.current) return;
      setError(null);
      setExpiredStart(null);
      setPicked(slot);
      idem.current = crypto.randomUUID();
      if (mode === "reschedule") {
        setStep("form");
        return;
      }
      choosing.current = true;
      try {
        const res = await api<{
          id: string;
          expires_in: number;
          title?: string;
          code?: string;
          alternatives?: { start: string }[];
        }>("slot-reservations", {
          method: "POST",
          body: JSON.stringify({
            event_type_id: eventType.id,
            start: slot.start,
            duration_min: duration,
            link_token: linkToken,
          }),
        });
        if (res.status === 201 && res.body.id && res.body.expires_in > 0)
          setReservation({
            id: res.body.id,
            until: Date.now() + res.body.expires_in * 1000,
          });
        else {
          setError({
            title: res.body.code === "slot_unavailable" ? t("taken") : (res.body.title ?? t("failed")),
            alternatives: res.body.alternatives?.map((a) => a.start),
          });
          setPicked(null);
          setRefresh((v) => v + 1);
          return;
        }
        setStep("form");
      } catch {
        setError({ title: t("failed") });
        setPicked(null);
      } finally {
        choosing.current = false;
      }
    },
    [duration, eventType.id, linkToken, mode, t],
  );

  const changeContact = (key: "phone" | "email", value: string) => {
    codeRequest.current += 1;
    setOtp({});
    setForm((current) => ({ ...current, [key]: value }));
  };

  const sendCode = async () => {
    const sequence = ++codeRequest.current;
    setError(null);
    setOtp((o) => ({ ...o, sending: true }));
    const res = await api<{
      otp_id: string;
      destination: string;
      channel: string;
      title?: string;
    }>("otp", {
      method: "POST",
      body: JSON.stringify({
        event_type_id: eventType.id,
        phone: form.phone,
        email: form.email || undefined,
      }),
    });
    if (sequence !== codeRequest.current) return;
    if (res.status === 201 && res.body.otp_id) setOtp({ id: res.body.otp_id, masked: res.body.destination });
    else {
      setOtp({});
      setError({ title: res.body.title ?? t("otpFailed") });
    }
  };

  const verifyCode = async (code: string) => {
    if (!otp.id) return;
    const sequence = ++codeRequest.current;
    setError(null);
    const res = await api<{ otp_token: string; title?: string }>("otp/verify", {
      method: "POST",
      body: JSON.stringify({ otp_id: otp.id, code }),
    });
    if (sequence !== codeRequest.current) return;
    if (res.status === 200 && res.body.otp_token) setOtp((o) => ({ ...o, token: res.body.otp_token }));
    else if (!res.status || res.status >= 500) setError({ title: t("otpUnavailable") });
    else setError({ title: res.body.title ?? t("otpWrong") });
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!picked || busy) return;
    setBusy(true);
    setError(null);
    const base = linkToken
      ? `links/${linkToken}/select`
      : mode === "reschedule"
        ? `bookings/${manageToken}/reschedule`
        : "bookings";
    const payload =
      mode === "reschedule"
        ? { start: picked.start, time_zone: tz, calendar: cal, locale: lang }
        : {
            ...(linkToken
              ? {}
              : {
                  event_type_id: eventType.id,
                  duration_min: duration,
                  slot_reservation_id: reservation?.id,
                }),
            start: picked.start,
            guest: {
              name: form.name,
              phone: form.phone || undefined,
              email: form.email || undefined,
              time_zone: tz,
              locale: lang,
              calendar: cal,
              channels: form.channels,
            },
            answers,
            location_choice: form.location || undefined,
            otp_token: otp.token,
            website: form.website || undefined,
            embed: embed || undefined,
            utm: Object.fromEntries(new URLSearchParams(location.search).entries()),
          };
    try {
      let pow: string | undefined;
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const res = await api<
          Created & {
            code?: string;
            title?: string;
            detail?: string;
            alternatives?: { start: string }[];
            errors?: { loc: string[]; msg: string }[];
            challenge?: { nonce: string; bits: number };
          }
        >(base, {
          method: "POST",
          headers: {
            "Idempotency-Key": idem.current,
            ...(pow ? { "X-Vaght-Pow": pow } : {}),
          },
          body: JSON.stringify(payload),
        });
        if ((res.status === 201 || res.status === 200) && res.body.id) {
          setCreated(res.body);
          setStep("done");
          setBusy(false);
          return;
        }
        if (res.status === 428 && res.body.challenge && attempt === 0) {
          const counter = await solveChallenge(res.body.challenge.nonce, res.body.challenge.bits);
          pow = `${res.body.challenge.nonce}:${counter}`;
          continue;
        }
        if (res.status === 403 && res.body.code === "otp_required") {
          setOtp({});
          setError({ title: t("otpNeeded") });
        } else if (res.status === 409 && res.body.code === "slot_unavailable") {
          setError({
            title: t("taken"),
            alternatives: res.body.alternatives?.map((a) => a.start),
          });
          setReservation(null);
          setRefresh((v) => v + 1);
          setStep("pick");
          setPicked(null);
        } else if (res.status === 410) {
          setError({
            title:
              res.body.code === "slot_reservation_expired"
                ? t("reservationExpired")
                : (res.body.title ?? t("reservationExpired")),
            alternatives: res.body.alternatives?.map((a) => a.start),
          });
          setReservation(null);
          setRefresh((v) => v + 1);
          setStep("pick");
          setPicked(null);
        } else if (res.status === 422 && res.body.errors) {
          setError({
            title: t("fixFields"),
            fields: Object.fromEntries(res.body.errors.map((e) => [String(e.loc.at(-1)), e.msg])),
          });
        } else setError({ title: res.body.title ?? t("failed") });
        break;
      }
    } catch {
      setError({ title: t("failed") });
    } finally {
      setBusy(false);
    }
  };

  const Title = embed ? "h2" : "h1"; // an embedded page belongs to somebody else's outline
  const needsApproval = mode === "book" && eventType.requires_approval;
  const needsOtp = eventType.require_phone_otp && !otp.token;
  const retryAvailability = (
    <Alert tone="danger" title={t("availabilityUnavailable")}>
      <Button type="button" variant="outline" onClick={() => setRefresh((value) => value + 1)}>
        <RefreshCw aria-hidden /> {errors("retry")}
      </Button>
    </Alert>
  );

  if (step === "done" && created)
    return <Confirmation created={created} eventType={eventType} lang={lang} tz={tz} mode={mode} />;

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]" data-step={step}>
      <div className="space-y-4">
        {error ? (
          <Alert tone="danger" title={error.title}>
            {error.alternatives?.length ? (
              <div className="mt-2 flex flex-wrap gap-2">
                {error.alternatives.map((start) => (
                  <Button
                    key={start}
                    size="sm"
                    variant="outline"
                    type="button"
                    onClick={() =>
                      void choose({
                        start,
                        end: start,
                        local: clock(start, tz, "en"),
                        host_local: "",
                      })
                    }
                  >
                    {dayTitle(cal, new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(new Date(start)), lang)} ·{" "}
                    {clock(start, tz, lang)}
                  </Button>
                ))}
              </div>
            ) : null}
          </Alert>
        ) : null}

        {step === "pick" ? (
          <section
            aria-label={t("pickTime")}
            className="space-y-4 rounded-card border border-line bg-surface p-4 sm:p-5"
          >
            <div className="flex flex-wrap items-center gap-3">
              {eventType.durations.length > 1 ? (
                <div role="radiogroup" aria-label={t("duration")} className="flex gap-1">
                  {eventType.durations.map((d) => (
                    <Button
                      key={d}
                      type="button"
                      size="sm"
                      variant={d === duration ? "primary" : "outline"}
                      role="radio"
                      aria-checked={d === duration}
                      onClick={() => {
                        setDuration(d);
                        setDay(null);
                      }}
                    >
                      {digits(d, lang)} {t("minutes")}
                    </Button>
                  ))}
                </div>
              ) : null}
              <div className="ms-auto flex flex-wrap items-center gap-2 text-sm">
                <Globe aria-hidden className="size-4 text-muted" />
                <NativeSelect
                  aria-label={t("timeZone")}
                  value={tz}
                  className="h-9 w-auto max-w-[14rem]"
                  onChange={(e) => {
                    setTz(e.target.value);
                    remember("tz", e.target.value);
                    setDay(null);
                    setMonth(monthOf(cal, todayIn(e.target.value)));
                  }}
                >
                  {zones.map((z) => (
                    <option key={z} value={z}>
                      {z.replace("_", " ")}
                    </option>
                  ))}
                </NativeSelect>
                <NativeSelect
                  aria-label={t("calendar")}
                  value={cal}
                  className="h-9 w-auto"
                  onChange={(e) => {
                    const c = e.target.value as Cal;
                    setCal(c);
                    remember("cal", c);
                    setMonth(monthOf(c, day ?? today));
                  }}
                >
                  <option value="jalali">{t("jalali")}</option>
                  <option value="gregorian">{t("gregorian")}</option>
                </NativeSelect>
              </div>
            </div>

            {holds.length ? (
              <div className="rounded-control bg-surface-2 p-3">
                <p className="mb-2 text-sm font-medium">{t("held")}</p>
                <div className="flex flex-wrap gap-2">
                  {holds.map((h) => (
                    <Button
                      key={h.id}
                      type="button"
                      variant="outline"
                      onClick={() =>
                        void choose({
                          start: h.start,
                          end: h.end,
                          local: clock(h.start, tz, "en"),
                          host_local: "",
                        })
                      }
                    >
                      {dayTitle(
                        cal,
                        new Intl.DateTimeFormat("en-CA", {
                          timeZone: tz,
                        }).format(new Date(h.start)),
                        lang,
                      )}{" "}
                      · {clock(h.start, tz, lang)}
                    </Button>
                  ))}
                </div>
              </div>
            ) : null}
            {proposed.length ? (
              <div className="rounded-control bg-warning-soft p-3">
                <p className="mb-2 text-sm font-medium">{t("proposed")}</p>
                <div className="flex flex-wrap gap-2">
                  {proposed.map((start) => (
                    <Button
                      key={start}
                      type="button"
                      variant="outline"
                      onClick={() =>
                        void choose({
                          start,
                          end: start,
                          local: clock(start, tz, "en"),
                          host_local: "",
                        })
                      }
                    >
                      {dayTitle(
                        cal,
                        new Intl.DateTimeFormat("en-CA", {
                          timeZone: tz,
                        }).format(new Date(start)),
                        lang,
                      )}{" "}
                      · {clock(start, tz, lang)}
                    </Button>
                  ))}
                </div>
              </div>
            ) : null}

            <div className="flex items-center justify-between">
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("previousMonth")}
                onClick={() => {
                  setDay(null);
                  setMonth(shiftMonth(month, -1));
                }}
                disabled={bounds.first <= today.slice(0, 8) + "01" && monthOf(cal, today) === month}
              >
                <ChevronRight aria-hidden className="ltr:rotate-180" />
              </Button>
              <h2 className="text-base font-semibold" aria-live="polite">
                {monthTitle(cal, month, lang)}
              </h2>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("nextMonth")}
                onClick={() => {
                  setDay(null);
                  setMonth(shiftMonth(month, 1));
                }}
              >
                <ChevronLeft aria-hidden className="ltr:rotate-180" />
              </Button>
            </div>
            <table
              className="w-full table-fixed border-separate border-spacing-1 text-center"
              aria-label={monthTitle(cal, month, lang)}
              aria-busy={loading}
            >
              <thead>
                <tr>
                  {WEEKDAYS[lang].map((w, i) => (
                    <th key={w} scope="col" className="pb-1 text-xs font-medium text-muted">
                      {w}
                      {i === 6 ? "" : ""}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {grid.map((week) => (
                  <tr key={week[0]?.iso}>
                    {week.map((cell) => {
                      const info = loading ? undefined : dayMap.get(cell.iso);
                      const free = Boolean(info && info.slots > 0 && cell.inMonth && cell.iso >= today);
                      const label = info?.holiday ? t(`holiday.${info.holiday.kind}`) : null;
                      const selected = day === cell.iso;
                      return (
                        <td key={cell.iso} className="p-0">
                          <button
                            type="button"
                            disabled={!free}
                            aria-pressed={selected}
                            aria-label={`${dayTitle(cal, cell.iso, lang)}${free ? "" : label ? ` — ${label}` : ""}`}
                            title={label ?? undefined}
                            onClick={() => {
                              setDay(cell.iso);
                              setError(null);
                            }}
                            className={[
                              "relative h-11 w-full rounded-control text-sm tabular-nums transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring",
                              !cell.inMonth ? "opacity-0 pointer-events-none" : "",
                              selected
                                ? "bg-fg text-bg font-semibold"
                                : free
                                  ? "bg-surface-2 font-medium hover:bg-sunken"
                                  : "text-muted",
                              info?.holiday && !free ? "bg-warning-soft/40" : "",
                            ].join(" ")}
                          >
                            {digits(cell.day, lang)}
                            {info?.holiday ? (
                              <span
                                aria-hidden
                                className="absolute bottom-1 start-1/2 size-1 -translate-x-1/2 rounded-full bg-warning"
                              />
                            ) : null}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            {loading ? <p role="status">{common("loading")}</p> : daysFailed ? retryAvailability : null}
            {!loading && !daysFailed && !days.some((d) => d.slots > 0) ? (
              <p className="text-sm text-muted">
                {next
                  ? t("firstAvailable", {
                      date: dayTitle(
                        cal,
                        new Intl.DateTimeFormat("en-CA", {
                          timeZone: tz,
                        }).format(new Date(next)),
                        lang,
                      ),
                    })
                  : t("noTimes")}
              </p>
            ) : null}
            {!loading && next && !days.some((d) => d.slots > 0) ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  const iso = new Intl.DateTimeFormat("en-CA", {
                    timeZone: tz,
                  }).format(new Date(next));
                  setMonth(monthOf(cal, iso));
                  setDay(iso);
                }}
              >
                {t("goToFirst")}
              </Button>
            ) : null}
            <ul className="flex flex-wrap gap-3 text-xs text-muted" aria-label={t("legend")}>
              <li>
                <span aria-hidden className="me-1 inline-block size-2 rounded-full bg-warning align-middle" />
                {t("holiday.official")} / {t("holiday.sudden")} / {t("holiday.possible")}
              </li>
            </ul>
          </section>
        ) : null}

        {step === "pick" && day && !loading && !daysFailed ? (
          <section
            aria-label={dayTitle(cal, day, lang)}
            className="space-y-3 rounded-card border border-line bg-surface p-4 sm:p-5"
          >
            <h2 className="text-base font-semibold">{dayTitle(cal, day, lang)}</h2>
            {loadingSlots ? <p role="status">{common("loading")}</p> : slotsFailed ? retryAvailability : null}
            {!loadingSlots && stale ? <p className="text-xs text-muted">{t("stale")}</p> : null}
            {!loadingSlots && !slotsFailed && slots.length === 0 ? (
              <p className="text-sm text-muted">{t("noTimesDay")}</p>
            ) : null}
            <ul className="grid grid-cols-3 gap-2 sm:grid-cols-4">
              {!loadingSlots &&
                slots.map((slot) => (
                  <li key={slot.start}>
                    <Button
                      type="button"
                      variant="outline"
                      block
                      onClick={() => void choose(slot)}
                      aria-label={`${digits(slot.local, lang)}${sameZone ? "" : ` (${digits(slot.host_local, lang)} ${hostTz.split("/").pop()})`}`}
                    >
                      <span className="tabular-nums">{digits(slot.local, lang)}</span>
                    </Button>
                    {!sameZone ? (
                      <span className="mt-0.5 block text-center text-[0.7rem] text-muted tabular-nums">
                        {digits(slot.host_local, lang)} · {hostTz.split("/").pop()?.replace("_", " ")}
                      </span>
                    ) : null}
                  </li>
                ))}
            </ul>
          </section>
        ) : null}

        {step === "form" && picked ? (
          <form
            onSubmit={submit}
            className="space-y-4 rounded-card border border-line bg-surface p-4 sm:p-5"
            aria-label={t("yourDetails")}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold">{mode === "reschedule" ? t("confirmMove") : t("yourDetails")}</h2>
              {reservation ? (
                <Badge tone="warning" dot>
                  {t("heldFor", {
                    time: `${digits(Math.floor(secondsLeft / 60), lang)}:${digits(String(secondsLeft % 60).padStart(2, "0"), lang)}`,
                  })}
                </Badge>
              ) : null}
            </div>
            <dl className="space-y-2 text-sm">
              {(sameZone ? [tz] : [tz, hostTz]).map((zone, i) => (
                <div key={zone}>
                  <dt className="text-muted">
                    {t(i ? "hostTime" : "when")} · <bdi dir="ltr">{zone}</bdi>
                  </dt>
                  <dd className="font-semibold tabular-nums">
                    {dayTitle(cal, todayIn(zone, new Date(picked.start)), lang)} · {clock(picked.start, zone, lang)}
                  </dd>
                </div>
              ))}
            </dl>
            {mode === "book" ? (
              <>
                <Field label={t("name")} required error={error?.fields?.name}>
                  <Input
                    name="name"
                    autoComplete="name"
                    required
                    minLength={2}
                    maxLength={120}
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                  />
                </Field>
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field
                    label={t("phone")}
                    optional={eventType.contact_required !== "phone"}
                    required={eventType.contact_required === "phone"}
                    error={error?.fields?.phone}
                    hint={t("phoneHint")}
                  >
                    <Input
                      name="phone"
                      type="tel"
                      ltr
                      inputMode="tel"
                      autoComplete="tel"
                      value={form.phone}
                      onChange={(e) => changeContact("phone", e.target.value)}
                    />
                  </Field>
                  <Field
                    label={t("email")}
                    optional={eventType.contact_required !== "email"}
                    required={eventType.contact_required === "email"}
                    error={error?.fields?.email}
                  >
                    <Input
                      name="email"
                      type="email"
                      ltr
                      autoComplete="email"
                      value={form.email}
                      onChange={(e) => changeContact("email", e.target.value)}
                    />
                  </Field>
                </div>
                {eventType.locations.length > 1 ? (
                  <Field label={t("whereToMeet")}>
                    <NativeSelect
                      value={form.location}
                      onChange={(e) => setForm({ ...form, location: e.target.value })}
                    >
                      {eventType.locations.map((l) => (
                        <option key={l.kind} value={l.kind}>
                          {l.label || t(`location.${l.kind}`)}
                        </option>
                      ))}
                    </NativeSelect>
                  </Field>
                ) : null}
                {isVideo(form.location) ? <p className="text-xs text-muted">{t("meetWarning")}</p> : null}
                {eventType.questions.map((q) => (
                  <Field
                    key={q.id}
                    label={lang === "fa" ? q.label_fa : (q.label_en ?? q.label_fa)}
                    required={q.required}
                    error={error?.fields?.[q.id]}
                  >
                    {q.type === "long_text" ? (
                      <Textarea
                        name={q.id}
                        value={(answers[q.id] as string) ?? ""}
                        onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })}
                      />
                    ) : q.type === "choice" ? (
                      <NativeSelect
                        name={q.id}
                        value={(answers[q.id] as string) ?? ""}
                        onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })}
                      >
                        <option value="">—</option>
                        {q.options.map((o) => (
                          <option key={o} value={o}>
                            {o}
                          </option>
                        ))}
                      </NativeSelect>
                    ) : q.type === "multi_choice" ? (
                      <Choices
                        label={lang === "fa" ? q.label_fa : (q.label_en ?? q.label_fa)}
                        options={q.options}
                        value={(answers[q.id] as string[]) ?? []}
                        onChange={(picked) => setAnswers({ ...answers, [q.id]: picked })}
                      />
                    ) : (
                      <Input
                        name={q.id}
                        ltr={q.type === "phone" || q.type === "link"}
                        value={(answers[q.id] as string) ?? ""}
                        onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })}
                      />
                    )}
                  </Field>
                ))}
                <fieldset className="space-y-2">
                  <legend className="text-sm font-medium">{t("remindMe")}</legend>
                  <div className="flex flex-wrap gap-3 text-sm">
                    {(["sms", "email"] as const).map((channel) => (
                      <label key={channel} className="inline-flex items-center gap-2">
                        <input
                          type="checkbox"
                          className="size-4 accent-[var(--accent)]"
                          checked={form.channels.includes(channel)}
                          onChange={(e) =>
                            setForm({
                              ...form,
                              channels: e.target.checked
                                ? [...form.channels, channel]
                                : form.channels.filter((c) => c !== channel),
                            })
                          }
                        />
                        {t(`channel.${channel}`)}
                      </label>
                    ))}
                  </div>
                </fieldset>
                {/* honeypot: a person never sees or fills it */}
                <div aria-hidden className="absolute -start-[9999px] h-0 w-0 overflow-hidden">
                  <label>
                    Website
                    <input
                      tabIndex={-1}
                      autoComplete="off"
                      name="website"
                      value={form.website}
                      onChange={(e) => setForm({ ...form, website: e.target.value })}
                    />
                  </label>
                </div>
                {eventType.require_phone_otp ? (
                  <div className="space-y-2 rounded-control bg-surface-2 p-3">
                    <p className="text-sm font-medium">{t("confirmPhone")}</p>
                    {otp.token ? (
                      <Badge tone="success" dot>
                        {t("phoneConfirmed")}
                      </Badge>
                    ) : otp.id ? (
                      <Field label={t("codeSentTo", { to: otp.masked ?? "" })}>
                        <Input
                          inputMode="numeric"
                          ltr
                          autoComplete="one-time-code"
                          maxLength={5}
                          pattern="[0-9۰-۹]{5}"
                          onChange={(e) => {
                            const v = e.target.value.replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 1776));
                            if (v.length === 5) void verifyCode(v);
                            else codeRequest.current += 1;
                          }}
                        />
                      </Field>
                    ) : (
                      <Button
                        type="button"
                        variant="outline"
                        loading={otp.sending}
                        disabled={!form.phone}
                        onClick={() => void sendCode()}
                      >
                        <MessageSquareText aria-hidden /> {t("sendCode")}
                      </Button>
                    )}
                  </div>
                ) : null}
                {eventType.privacy_note ? (
                  <p className="text-xs text-muted">{eventType.privacy_note}</p>
                ) : (
                  <p className="text-xs text-muted">{t("privacy")}</p>
                )}
              </>
            ) : null}
            {needsApproval ? <p className="text-sm text-muted">{t("approvalNotice")}</p> : null}
            <div className="flex flex-wrap gap-2">
              <Button type="submit" loading={busy} disabled={needsOtp && mode === "book"}>
                {mode === "reschedule" ? t("move") : needsApproval ? t("requestTime") : t("confirm")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setStep("pick");
                  setPicked(null);
                  if (reservation)
                    void api(`slot-reservations/${reservation.id}`, {
                      method: "DELETE",
                    });
                  setReservation(null);
                }}
              >
                <ArrowLeft aria-hidden className="rtl:rotate-180" /> {t("back")}
              </Button>
            </div>
          </form>
        ) : null}
      </div>

      <aside
        className="space-y-3 rounded-card border border-line bg-surface p-4 text-sm lg:sticky lg:top-4 lg:self-start"
        aria-label={eventType.title}
      >
        <Title className="text-base font-semibold">{eventType.title}</Title>
        {eventType.host ? <p className="text-muted">{eventType.host.display_name}</p> : null}
        <p className="flex items-center gap-2">
          <Clock aria-hidden className="size-4 text-muted" />
          {digits(duration, lang)} {t("minutes")}
        </p>
        {eventType.locations.length ? (
          <p className="flex items-center gap-2">
            <IntegrationMark
              provider={eventType.locations[0]?.kind}
              size={17}
              fallback={<MapPin aria-hidden className="size-4 text-muted" />}
            />
            {eventType.locations.map((l) => l.label || t(`location.${l.kind}`)).join("، ")}
          </p>
        ) : null}
        {eventType.description ? <p className="whitespace-pre-line text-muted">{eventType.description}</p> : null}
        {!needsApproval || step === "pick" ? (
          <p className="text-xs text-muted">{needsApproval ? t("approvalNotice") : t("detailsAfter")}</p>
        ) : null}
      </aside>
    </div>
  );
}

/** Several answers to one question. */
function Choices({
  label,
  options,
  value,
  onChange,
  id,
  "aria-describedby": describedBy,
}: {
  label: string;
  options: string[];
  value: string[];
  onChange: (picked: string[]) => void;
  id?: string;
  "aria-describedby"?: string;
}) {
  return (
    <div id={id} role="group" aria-label={label} aria-describedby={describedBy} className="grid gap-2">
      {options.map((option) => (
        <CheckboxField
          key={option}
          label={option}
          checked={value.includes(option)}
          onCheckedChange={(on) => onChange(on === true ? [...value, option] : value.filter((v) => v !== option))}
        />
      ))}
    </div>
  );
}

function Confirmation({
  created,
  eventType,
  lang,
  tz,
  mode,
}: {
  created: Created;
  eventType: PublicEventType;
  lang: Lang;
  tz: string;
  mode: string;
}) {
  const t = useTranslations("book");
  const token = created.manage_url.split("/b/")[1]?.split(/[?#]/)[0] ?? "";
  const hostTz = created.host_time_zone ?? eventType.time_zone;
  const waiting = created.status === "pending_approval";
  return (
    <section aria-live="polite" className="mx-auto max-w-xl space-y-4 rounded-card border border-line bg-surface p-5">
      <Alert
        tone={waiting ? "warning" : "success"}
        title={waiting ? t("requested") : mode === "reschedule" ? t("moved") : t("booked")}
      >
        {waiting ? t("requestedBody") : eventType.title}
      </Alert>
      <dl className="space-y-2 text-sm">
        <div>
          <dt className="text-muted">
            {t("when")} · <bdi dir="ltr">{created.guest_time_zone ?? tz}</bdi>
          </dt>
          <dd className="text-base font-semibold">{created.display.guest}</dd>
        </div>
        {tz !== hostTz ? (
          <div>
            <dt className="text-muted">
              {t("hostTime")} · <bdi dir="ltr">{hostTz}</bdi>
            </dt>
            <dd>{created.display.host_guest_calendar ?? created.display.host}</dd>
          </div>
        ) : null}
        {waiting ? null : isSharedRoom(created.location.kind) ? (
          created.status === "confirmed" && (
            <div>
              <dt className="sr-only">{t("where")}</dt>
              <dd>
                <RoomAccess status={created.status} kind={created.location.kind} url={created.location.url} />
              </dd>
            </div>
          )
        ) : created.location.kind === "meet" || created.location.kind === "zoom_managed" ? (
          created.status === "confirmed" && (
            <div>
              <dt className="sr-only">{t("where")}</dt>
              <dd>
                <MeetAccess
                  provider={created.location.kind}
                  key={created.id}
                  guestToken={token}
                  url={created.location.url}
                  write={created.calendar_write}
                />
              </dd>
            </div>
          )
        ) : created.location.kind === "phone" ? (
          <div>
            <dt className="text-muted">{t("where")}</dt>
            <dd>
              <PhoneCall caller={created.location.phone_by} />
            </dd>
          </div>
        ) : created.location.url || created.location.address ? (
          <div>
            <dt className="text-muted">{t("where")}</dt>
            <dd>
              {created.location.url ? (
                <a
                  className="text-accent underline"
                  href={created.location.url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {created.location.url}
                </a>
              ) : null}
              {created.location.address ? <span>{created.location.address}</span> : null}
              {created.location.map_url ? (
                <>
                  {" "}
                  ·{" "}
                  <a
                    className="text-accent underline"
                    href={created.location.map_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {t("map")}
                  </a>
                </>
              ) : null}
            </dd>
          </div>
        ) : (
          <div>
            <dt className="text-muted">{t("where")}</dt>
            <dd>{t("linkLater")}</dd>
          </div>
        )}
      </dl>
      {created.status === "confirmed" ? (
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline">
            <a href={`/api/v/bookings/${token}/ics`}>
              <CalendarPlus aria-hidden />
              {t("addIcs")}
            </a>
          </Button>
          <Button asChild variant="outline">
            <a href={calendarDraft("google", created, eventType.title)} target="_blank" rel="noopener noreferrer">
              <IntegrationMark provider="google" size={17} />
              Google
            </a>
          </Button>
          <Button asChild variant="outline">
            <a href={calendarDraft("outlook", created, eventType.title)} target="_blank" rel="noopener noreferrer">
              <IntegrationMark provider="outlook" size={17} />
              Outlook
            </a>
          </Button>
        </div>
      ) : null}
      <p className="text-sm text-muted">
        {t("manageHint")}{" "}
        <a className="text-accent underline" href={`${lang === "en" ? "/en" : ""}/b/${token}`}>
          {t("manage")}
        </a>
      </p>
    </section>
  );
}
