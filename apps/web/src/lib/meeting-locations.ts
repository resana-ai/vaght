import type { CalendarCheck, LocationOption, Me } from "./types";

export type Place = LocationOption["kind"];
export const locationKinds = [
  "meet",
  "jitsi",
  "zoom_managed",
  "zoom",
  "teams",
  "sohbat",
  "in_person",
  "phone",
  "custom",
] as const;
export type SharedRoom = "jitsi" | "zoom" | "teams";
export type MeetingAccess = {
  providers: Me["providers"];
  allowed: string[];
  meetReady: boolean;
  calendarCheck?: { label: string; result: CalendarCheck; lastSynced: string | null; zone: string };
  admin: boolean;
  team?: boolean;
};

export function isSharedRoom(kind: string): kind is SharedRoom {
  return kind === "jitsi" || kind === "zoom" || kind === "teams";
}

export function isVideo(kind: string): boolean {
  return isSharedRoom(kind) || kind === "meet" || kind === "zoom_managed" || kind === "sohbat";
}

/** The API is authoritative. These checks prevent unsafe links from becoming browser controls. */
function providerTarget(raw: string): URL | null {
  if (raw.length > 500 || !/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\//i.test(raw))
    return null;
  if (/[^!-~]|[\\#]/.test(raw)) return null;
  try {
    const target = new URL(raw);
    if (target.protocol !== "https:" || target.username || target.password || target.port) return null;
    const path = raw.slice(raw.indexOf("/", 8)).split("?")[0];
    if (target.pathname !== path) return null;
    const keys = [...target.searchParams.keys()];
    if (keys.length > 3 || new Set(keys).size !== keys.length) return null;
    if ([...target.searchParams.values()].some((v) => !v || /[\\\p{Cc}]/u.test(v))) return null;
    return target;
  } catch {
    return null;
  }
}

export function jitsiOrigin(value: Me["providers"][string] | undefined): string | null {
  if (typeof value !== "string" || value.length > 350 || value.includes("?")) return null;
  const target = providerTarget(value.replace(/\/$/, "") + "/");
  if (!target || !/^(?:\/[a-z0-9_-]+)*\/$/i.test(target.pathname)) return null;
  return target.href.slice(0, -1);
}

export function roomUrl(kind: SharedRoom, raw?: string | null, expectedJitsiBase?: string): string | null {
  if (!raw) return null;
  const target = providerTarget(raw);
  if (!target) return null;
  const { hostname, pathname, searchParams } = target;
  const params = [...searchParams.entries()];
  if (kind === "jitsi") {
    // The booking API generates this capability. No room is constructed on the client.
    if (raw.includes("?") || !/^(?:\/[A-Za-z0-9_-]+)*\/vaght-[a-f0-9]{48}$/.test(pathname)) return null;
    if (
      expectedJitsiBase !== undefined &&
      target.href.slice(0, target.href.lastIndexOf("/")) !== jitsiOrigin(expectedJitsiBase)
    )
      return null;
    return target.href;
  }
  const password = (key: string) => params.every(([k, v]) => k === key && /^[A-Za-z0-9._~-]{1,160}$/.test(v));
  if (kind === "zoom") {
    if (hostname !== "zoom.us" && !hostname.endsWith(".zoom.us")) return null;
    return /^\/j\/\d{9,11}\/?$/.test(pathname) && password("pwd") ? target.href : null;
  }
  if (hostname !== "teams.microsoft.com" && hostname !== "teams.live.com") return null;
  if (/^\/meet\/\d{7,20}\/?$/.test(pathname)) return password("p") ? target.href : null;
  try {
    if (
      hostname !== "teams.microsoft.com" ||
      !/^\/l\/meetup-join\/19:meeting_[A-Za-z0-9._=-]+@thread\.v2\/0\/?$/.test(decodeURIComponent(pathname))
    )
      return null;
    return params.every(([k]) => k === "context" || k === "anon") ? target.href : null;
  } catch {
    return null;
  }
}

export function availability(kind: Place, access: MeetingAccess) {
  if (access.allowed.length && !access.allowed.includes(kind)) return "restricted";
  if (kind === "zoom_managed" && access.team) return "disabled";
  if (isVideo(kind) && access.providers[kind === "meet" ? "google" : kind] !== true) return "disabled";
  if (kind === "jitsi" && !jitsiOrigin(access.providers.jitsi_base_url)) return "disabled";
  if (kind === "meet" && !access.meetReady) return "setup";
  return "ready";
}
