import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderUI } from "@/test/intl";
import { RoomAccess } from "./room-access";

const zoom = "https://us02web.zoom.us/j/12345678901?pwd=SampleOnly";
const jitsi = "https://conference.example.test/team/vaght-" + "b".repeat(48);

it.each(["pending_approval", "cancelled", "rescheduled", "completed", "no_show"])(
  "hides even a previously supplied room on a %s booking",
  (status) => {
    const view = renderUI(<RoomAccess kind="zoom" status={status} url={zoom} />, "fa");
    expect(screen.queryByRole("link")).toBeNull();
    expect(view.container.innerHTML).not.toContain(zoom);
  },
);

it.each([
  ["jitsi", jitsi, "Jitsi Meet"],
  ["teams", "https://teams.microsoft.com/meet/123456789", "Microsoft Teams"],
  ["zoom", zoom, "Zoom"],
])("joins confirmed %s rooms without sending the booking address", (kind, url, label) => {
  renderUI(<RoomAccess kind={kind} status="confirmed" url={url} />, "en");
  const control = screen.getByRole("link", { name: "Join on " + label });
  const mark = document.querySelector(`img[src="/integrations/${kind}.svg"]`);
  expect(mark?.getAttribute("alt")).toBe("");
  expect(mark?.getAttribute("aria-hidden")).toBe("true");
  expect(control.getAttribute("href")).toBe(url);
  expect(control.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(control.getAttribute("rel")).toContain("noreferrer");
  expect(document.body.textContent).not.toContain("SampleOnly");
  expect(document.body.textContent).not.toContain("vaght-");
});

it("hides invalid destinations and points the guest to the host", () => {
  renderUI(<RoomAccess kind="jitsi" status="confirmed" jitsiBase="https://other.example.test" url={jitsi} />, "en");
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByText(/Contact the host/)).toBeTruthy();
});
