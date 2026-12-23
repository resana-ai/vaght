import "server-only";
import { cookies } from "next/headers";
import { SESSION_COOKIE } from "./constants";
import type { MeetingAccess } from "./meeting-locations";
import { googleReadiness, meetingCalendar } from "./google-calendar";
import type { CalendarList, Me } from "./types";
import { call } from "./v";

export async function hasSession(): Promise<boolean> {
  return (await cookies()).has(SESSION_COOKIE);
}

/** The signed-in user in the active organisation, or null when the session is gone. */
export async function getMe(): Promise<Me | null> {
  const result = await call<Me>("GET", "/v1/me");
  if (result.status === 401) return null;
  if (!result.ok || !result.data) throw new Error(`Could not load the current user (${result.status})`);
  return result.data;
}

/** A failed or unavailable calendars endpoint must never imply permission to generate Meet links. */
export async function meetingAccess(me: Me | null): Promise<MeetingAccess> {
  const result = me?.providers.google ? await call<CalendarList>("GET", "/v1/calendars").catch(() => null) : null;
  const calendars = result?.ok ? result.data : undefined;
  return {
    providers: me?.providers ?? {},
    allowed: me?.allowed_locations ?? [],
    meetReady: googleReadiness(calendars?.items ?? []).meet,
    calendarCheck: calendars ? meetingCalendar(calendars, me?.host?.time_zone ?? "Asia/Tehran") : undefined,
    admin: me?.is_admin === true,
  };
}
