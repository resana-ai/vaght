import { describe, expect, it } from "vitest";
import { tehranWallClock, zonedToUtcIso } from "./tz";

describe("a typed wall-clock time becomes an instant", () => {
  it("uses Tehran's fixed +03:30", () => {
    expect(zonedToUtcIso("2026-10-03T10:30", "Asia/Tehran")).toBe("2026-10-03T07:00:00Z");
    expect(zonedToUtcIso("2026-01-03T10:30", "Asia/Tehran")).toBe("2026-01-03T07:00:00Z");
  });

  it("comes back as the same Tehran wall clock", () => {
    expect(tehranWallClock("2026-10-03T07:00:00Z")).toBe("2026-10-03T10:30");
    expect(zonedToUtcIso(tehranWallClock("2026-10-02T20:30:00+00:00"), "Asia/Tehran")).toBe("2026-10-02T20:30:00Z");
  });

  it("follows a zone's summer time", () => {
    expect(zonedToUtcIso("2026-07-01T09:00", "Europe/Berlin")).toBe("2026-07-01T07:00:00Z");
    expect(zonedToUtcIso("2026-12-01T09:00", "Europe/Berlin")).toBe("2026-12-01T08:00:00Z");
  });

  it("reads midnight when no time is given", () => {
    expect(zonedToUtcIso("2026-10-03", "Asia/Tehran")).toBe("2026-10-02T20:30:00Z");
  });
});
