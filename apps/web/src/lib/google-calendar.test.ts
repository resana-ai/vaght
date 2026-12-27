import { describe, expect, it } from "vitest";
import {
  calendarAuthorization,
  calendarDraft,
  calendarReturnTo,
  canWrite,
  googleReadiness,
  meetingCalendar,
  meetUrl,
} from "./google-calendar";
import type { CalendarLink } from "./types";

const grant: CalendarLink = {
  id: "cal_local",
  provider: "google",
  label: "Personal",
  status: "active",
  check_conflicts: true,
  write_target: true,
  scope_level: "events",
  last_synced_at: "2026-10-01T00:00:00Z",
  last_error: null,
};

describe("Google calendar permissions", () => {
  it("limits consent to the exact Core route and returns to the correct language", () => {
    const origin = "https://core.example.com";
    const route = "/calendar/google/connect/cn_id";
    expect(calendarAuthorization(origin + route, origin + "/resana")).toBe(origin + route);
    for (const candidate of [
      origin + route + "?redirect=elsewhere",
      origin + route + "#x",
      origin + "/different",
      "https://elsewhere.test" + route,
      "https://core.example.com.evil.test" + route,
      "https://person@core.example.com" + route,
      "javascript:void(0)",
      "/calendar/google/connect/x",
    ])
      expect(calendarAuthorization(candidate, origin)).toBeNull();
    expect(calendarReturnTo(origin, "en")).toBe(origin + "/en/app/calendars");
    expect(calendarReturnTo(origin, "fa")).toBe(origin + "/app/calendars");
  });

  it("reports conflict checks and video capability independently", () => {
    const free = { ...grant, scope_level: "freebusy" };
    expect(googleReadiness([grant])).toMatchObject({ conflicts: true, meet: true });
    expect(googleReadiness([free])).toMatchObject({ conflicts: true, meet: false });
    expect(canWrite(free)).toBe(false);
    expect(googleReadiness([{ ...grant, check_conflicts: false }])).toMatchObject({ conflicts: false, meet: true });
    expect(googleReadiness([{ ...grant, last_synced_at: null }]).conflicts).toBe(false);
    expect(googleReadiness([{ ...grant, write_target: false }])).toMatchObject({ authorized: true, meet: false });
    for (const status of ["pending", "error", "revoked"]) {
      expect(googleReadiness([{ ...grant, status }])).toMatchObject({ linked: false, conflicts: false, meet: false });
    }
    expect(googleReadiness([{ ...grant, provider: "internal" }]).meet).toBe(false);
  });

  it("keeps the last useful calendar label but drops private identifiers and raw provider errors", () => {
    const failed = { ...grant, last_error: "sensitive", connection_id: "private" };
    expect(googleReadiness([failed]).meet).toBe(false);
    expect(googleReadiness([{ ...grant, last_synced_at: null }]).meet).toBe(false);
    expect(meetingCalendar({ items: [failed] }, "UTC")).toEqual({
      label: grant.label,
      result: "failed",
      lastSynced: grant.last_synced_at,
      zone: "UTC",
    });
    expect(meetingCalendar({ items: [], google_reconnect: grant }, "UTC")).toEqual({
      label: grant.label,
      result: "reconnect",
      lastSynced: grant.last_synced_at,
      zone: "UTC",
    });
  });

  it("only accepts a canonical Google Meet destination", () => {
    const url = "https://meet.google.com/abc-defg-hij";
    expect(meetUrl(url)).toBe(url);
    for (const bad of [
      url + "?name=guest",
      "https://meet.google.com.evil.test/abc-defg-hij",
      "javascript:void(0)",
      "//meet.google.com/abc-defg-hij",
    ]) {
      expect(meetUrl(bad)).toBeNull();
    }
  });

  it("sends just the title and UTC times to guest calendar drafts", () => {
    const booking = {
      start: "2026-04-03T09:00:00+03:30",
      end: "2026-04-03T10:00:00+03:30",
      manage_url: "https://example.test/b/private-token",
    };
    const google = new URL(calendarDraft("google", booking, "Review"));
    const outlook = new URL(calendarDraft("outlook", booking, "Review"));
    expect(google.searchParams.get("dates")).toBe("20260403T053000Z/20260403T063000Z");
    expect(outlook.searchParams.get("startdt")).toBe("2026-04-03T05:30:00.000Z");
    for (const link of [google, outlook]) expect(link.href).not.toContain("private-token");
  });
});
