import { fireEvent, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, it } from "vitest";
import { type MeetingAccess, type Place } from "@/lib/meeting-locations";
import { renderUI } from "@/test/intl";
import { LocationPicker } from "./location-picker";

const access: MeetingAccess = {
  providers: { google: true, teams: true, jitsi: true, jitsi_base_url: "https://rooms.example.test/team", zoom: true },
  allowed: ["jitsi", "teams", "zoom", "meet"],
  meetReady: false,
  admin: true,
};

function Picker({ settings = access }: { settings?: MeetingAccess } = {}) {
  const [value, change] = useState<Place>("jitsi");
  const [url, input] = useState("");
  return <LocationPicker value={value} access={settings} onChange={change} enteredUrl={url} onUrl={input} />;
}

it("shows the configured Jitsi server and lets the host review provider or policy gaps", () => {
  renderUI(<Picker />, "en");
  expect(screen.getByText("https://rooms.example.test/team")).toBeTruthy();
  expect(document.querySelector('input[name="url"]')).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: /Google Meet/ }));
  expect(screen.getByRole("link").getAttribute("href")).toBe("/en/app/calendars");
  fireEvent.click(screen.getByRole("radio", { name: /In person/ }));
  expect(screen.getByRole("link").getAttribute("href")).toBe("/en/app/team/page");
});

it("provides immediate field-level feedback for pasted links", () => {
  renderUI(<Picker />, "en");
  fireEvent.click(screen.getByRole("radio", { name: /^Zoom/ }));
  const field = screen.getByRole("textbox", { name: /Meeting link/ });
  fireEvent.change(field, { target: { value: "https://other.example.org/j/123456789" } });
  expect(field.getAttribute("aria-invalid")).toBe("true");
  fireEvent.change(field, { target: { value: "https://zoom.us/j/123456789" } });
  expect(field.getAttribute("aria-invalid")).toBeNull();
});

it("keeps automatic meetings distinct from host links", () => {
  const settings = {
    ...access,
    providers: { ...access.providers, zoom_managed: true },
    allowed: ["zoom", "zoom_managed"],
  };
  renderUI(<Picker settings={settings} />, "en");
  fireEvent.click(screen.getByRole("radio", { name: /Automatic Zoom/ }));
  expect(document.querySelector('input[name="url"]')).toBeNull();
  expect(screen.getByText(/separate meeting on your Zoom account/)).toBeTruthy();
  expect(document.querySelector('input[name="location_kind"]:checked')?.getAttribute("value")).toBe("zoom_managed");
  fireEvent.click(screen.getByRole("radio", { name: /^Zoom/ }));
  expect(screen.getByRole("textbox", { name: /Meeting link/ })).toBeTruthy();
});

it("explains enrollment when the organization permits Zoom but the host is ineligible", () => {
  renderUI(<Picker settings={{ ...access, allowed: ["zoom_managed"] }} />, "en");
  fireEvent.click(screen.getByRole("radio", { name: /Automatic Zoom/ }));
  expect(screen.getByText(/enable your Zoom host account/)).toBeTruthy();
});

it("limits automatic Zoom rooms to personal event types", () => {
  renderUI(
    <Picker
      settings={{
        ...access,
        team: true,
        allowed: ["zoom_managed"],
        providers: { ...access.providers, zoom_managed: true },
      }}
    />,
    "en",
  );
  fireEvent.click(screen.getByRole("radio", { name: /Automatic Zoom/ }));
  expect(screen.getByText(/For a team event/)).toBeTruthy();
});

it("offers only permitted manual links when Meet authorization expires", () => {
  renderUI(
    <Picker
      settings={{
        ...access,
        allowed: ["meet", "teams"],
        calendarCheck: {
          label: "Interviews",
          result: "reconnect",
          lastSynced: "2026-10-02T06:00:00Z",
          zone: "Europe/Berlin",
        },
      }}
    />,
    "en",
  );
  fireEvent.click(screen.getByRole("radio", { name: /Google Meet/ }));
  expect(screen.getByText(/Interviews/)).toBeInTheDocument();
  expect(screen.getByText(/Google access has ended/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Reconnect/ })).toHaveAttribute("href", "/en/app/calendars");
  expect(screen.queryByRole("button", { name: /Zoom/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Use a Microsoft Teams link/ }));
  expect(screen.getByRole("radio", { name: /Microsoft Teams/ })).toBeChecked();
  const field = screen.getByRole("textbox", { name: /Meeting link/ });
  fireEvent.change(field, { target: { value: "https://teams.microsoft.com/meet/1234567890" } });
  expect(field.getAttribute("aria-invalid")).toBeNull();
});

it("shows the successful Google check in the host's time zone", () => {
  renderUI(
    <Picker
      settings={{
        ...access,
        meetReady: true,
        calendarCheck: {
          label: "Interviews",
          result: "passed",
          lastSynced: "2026-10-02T06:00:00Z",
          zone: "Europe/Berlin",
        },
      }}
    />,
    "en",
  );
  fireEvent.click(screen.getByRole("radio", { name: /Google Meet/ }));
  expect(screen.getByText(/Interviews/)).toBeInTheDocument();
  expect(screen.getByText(/Availability check passed/)).toBeInTheDocument();
  expect(screen.getByText(/08:00/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Use a/ })).toBeNull();
});
