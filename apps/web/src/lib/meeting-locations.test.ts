import { describe, expect, it } from "vitest";
import { availability, jitsiOrigin, roomUrl, type MeetingAccess } from "./meeting-locations";

const server = "https://video.example.test/workspace";
const access: MeetingAccess = {
  providers: { google: true, jitsi: true, jitsi_base_url: server, zoom: true, teams: true },
  meetReady: false,
  allowed: ["jitsi", "zoom", "teams", "meet"],
  admin: false,
};

describe("Meeting policy", () => {
  it("checks allowed locations, deployment and target independently", () => {
    expect(availability("meet", access)).toBe("setup");
    expect(availability("meet", { ...access, meetReady: true })).toBe("ready");
    expect(availability("jitsi", access)).toBe("ready");
    expect(availability("jitsi", { ...access, allowed: ["meet"] })).toBe("restricted");
    expect(availability("jitsi", { ...access, providers: { jitsi: true } })).toBe("disabled");
    expect(availability("teams", { ...access, providers: {} })).toBe("disabled");
    expect(availability("zoom", access)).toBe("ready");
  });
  it("only renders generated rooms from the configured Jitsi path for the host", () => {
    const room = server + "/vaght-" + "e".repeat(48);
    expect(jitsiOrigin(server + "/")).toBe(server);
    expect(roomUrl("jitsi", room, server)).toBe(room);
    expect(roomUrl("jitsi", room + "?invite=1", server)).toBeNull();
    expect(roomUrl("jitsi", room, "https://video.example.test/other")).toBeNull();
    expect(roomUrl("jitsi", "https://video.example.test/invite", server)).toBeNull();
    for (const unsafe of [
      "https://user@host.invalid",
      "https://video.test:444",
      "http://video.example.test",
      "https://example.test/../a",
      "//other.test",
    ]) {
      expect(jitsiOrigin(unsafe)).toBeNull();
    }
  });
  it.each([
    ["zoom", "https://us02web.zoom.us/j/12345678901?pwd=abc"],
    ["zoom", "https://zoom.us/j/123456789"],
    ["teams", "https://teams.microsoft.com/l/meetup-join/19%3ameeting_ABC%40thread.v2/0?context=%7B%7D"],
    ["teams", "https://teams.live.com/meet/123456789?p=a"],
    ["teams", "https://teams.microsoft.com/meet/123456789?p=demo"],
  ] as const)("accepts valid host-provided %s links", (name, value) => {
    expect(roomUrl(name, value)).toBe(value);
  });
  it("rejects cross-provider navigation, malformed routes and unexpected parameters", () => {
    for (const value of [
      "https://zoom.us/j/1234",
      "https://zoom.us.test/j/123456789",
      "https://zoom.us/j/123456789?pwd=a&pwd=b",
      "https://zoom.us/j/123456789?redirect=test",
      "https://zoom.us:443/j/123456789",
      "https://teams.microsoft.com/meet/12345678",
    ]) {
      expect(roomUrl("zoom", value)).toBeNull();
    }
    for (const value of [
      "https://teams.microsoft.com/meet/123?p=1",
      "https://example.test/meet/987654321",
      "https://teams.live.com/meet/123456789?url=a",
      "https://teams.microsoft.com/l/meetup-join/%/0",
    ]) {
      expect(roomUrl("teams", value)).toBeNull();
    }
  });
});
