import type { CalendarCheck, CalendarLink, CalendarList } from "./types";

/** The product returns to a fixed page. Only Core may initiate the provider redirect. */
export function calendarReturnTo(appUrl: string, locale: string): string {
  return new URL(locale === "en" ? "/en/app/calendars" : "/app/calendars", appUrl).href;
}

export function calendarAuthorization(raw: string, issuer: string): string | null {
  try {
    const target = new URL(raw);
    const trusted = new URL(issuer);
    const local = /^(localhost|127\.0\.0\.1|\[::1\]|[a-z0-9-]+\.localhost)$/i.test(target.hostname);
    if (target.protocol !== "https:" && !(local && target.protocol === "http:")) return null;
    if (target.origin !== trusted.origin || target.username || target.password || target.search || target.hash)
      return null;
    if (!/^\/calendar\/google\/connect\/[a-zA-Z0-9_-]{1,128}$/.test(target.pathname)) return null;
    return target.href;
  } catch {
    return null;
  }
}

export function meetUrl(raw?: string): string | null {
  if (!raw || !/^https:\/\/meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}\/?$/.test(raw)) return null;
  return raw;
}

export function canWrite(link: CalendarLink) {
  return (
    link.provider !== "internal" &&
    link.status === "active" &&
    (link.provider !== "google" || link.scope_level === "events")
  );
}

export function calendarCheck(link: CalendarLink): CalendarCheck {
  if (link.status === "revoked") return "reconnect";
  if (link.last_error || link.status === "error") return "failed";
  if (link.status === "pending") return "consent";
  if (!link.last_synced_at) return "untested";
  return link.check_result ?? "passed";
}

/** Send only a human-readable check to the meeting editor. The connection stays on the server. */
export function meetingCalendar(list: CalendarList, zone: string) {
  const google = list.items.filter((link) => link.provider === "google");
  const link = google.find((l) => l.write_target) ?? google.at(-1);
  if (link) return { label: link.label, result: calendarCheck(link), lastSynced: link.last_synced_at, zone };
  const gone = list.google_reconnect;
  if (gone) return { label: gone.label, result: "reconnect" as const, lastSynced: gone.last_synced_at, zone };
}

export function googleReadiness(links: CalendarLink[]) {
  const google = links.filter((link) => link.provider === "google");
  const active = google.filter((link) => link.status === "active");
  const synced = active.filter((link) => calendarCheck(link) === "passed");
  const events = active.filter(canWrite);
  return {
    linked: active.length > 0,
    pending: google.some((link) => link.status === "pending"),
    conflicts: synced.some((link) => link.check_conflicts),
    authorized: events.length > 0,
    meet: events.some((link) => link.write_target && calendarCheck(link) === "passed"),
  };
}

/** Never include a private management URL or guest contact data in a third-party template. */
export function calendarDraft(provider: "google" | "outlook", booking: { start: string; end: string }, title: string) {
  const iso = (stamp: string) => new Date(stamp).toISOString();
  const compact = (stamp: string) => iso(stamp).replace(/[-:]/g, "").replace(/\.\d+/, "");
  if (provider === "google") {
    const query = new URLSearchParams({
      action: "TEMPLATE",
      text: title,
      dates: `${compact(booking.start)}/${compact(booking.end)}`,
    });
    return `https://calendar.google.com/calendar/render?${query}`;
  }
  const query = new URLSearchParams({
    path: "/calendar/action/compose",
    rru: "addevent",
    subject: title,
    startdt: iso(booking.start),
    enddt: iso(booking.end),
  });
  return `https://outlook.live.com/calendar/0/deeplink/compose?${query}`;
}
