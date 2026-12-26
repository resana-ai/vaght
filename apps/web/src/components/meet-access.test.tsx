import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { renderUI } from "@/test/intl";
import { MeetAccess } from "./meet-access";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
afterEach(() => vi.unstubAllGlobals());

it("refreshes a pending guest booking and exposes a safe meeting link", async () => {
  const url = "https://meet.google.com/abc-defg-hij";
  const read = vi.fn().mockResolvedValue(
    Response.json({
      status: "confirmed",
      calendar_write: "ok",
      location: { kind: "meet", url },
    }),
  );
  vi.stubGlobal("fetch", read);
  renderUI(<MeetAccess write="pending" guestToken="private_token" />, "en");
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  const join = await screen.findByRole("link", { name: /Join meeting/ });
  expect(read).toHaveBeenCalledWith(
    "/api/v/bookings/private_token",
    expect.objectContaining({ cache: "no-store", referrerPolicy: "no-referrer" }),
  );
  expect(join.getAttribute("href")).toEqual(url);
  expect(join.getAttribute("rel")).toContain("noreferrer");
});

it("blocks access to a rescheduled meeting during a late refresh", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json({
        status: "rescheduled",
        location: { kind: "meet", url: "https://meet.google.com/abc-defg-hij" },
      }),
    ),
  );
  renderUI(<MeetAccess write="pending" guestToken="previous" />, "en");
  fireEvent.click(screen.getByRole("button"));
  await screen.findByText(/booking has changed/);
  expect(screen.queryByRole("link")).toBeNull();
});

it("routes the host to setup if calendar creation fails", () => {
  renderUI(<MeetAccess write="failed" host />, "fa");
  expect(screen.getByRole("link").getAttribute("href")).toBe("/app/calendars");
});

it("checks Zoom provisioning on the existing private booking and offers a confirmed room", async () => {
  const url = "https://us02web.zoom.us/j/12345678901?pwd=DemoPass";
  const read = vi.fn().mockResolvedValue(
    Response.json({
      status: "confirmed",
      calendar_write: "ok",
      location: { kind: "zoom_managed", url },
    }),
  );
  vi.stubGlobal("fetch", read);
  renderUI(<MeetAccess provider="zoom_managed" write="pending" guestToken="test_booking" />, "en");
  expect(screen.getByText(/Zoom is setting up/)).toBeTruthy();
  expect(screen.queryByRole("link")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  const link = await screen.findByRole("link", { name: "Join Zoom meeting" });
  expect(read).toHaveBeenCalledWith("/api/v/bookings/test_booking", expect.objectContaining({ cache: "no-store" }));
  expect(link.getAttribute("href")).toBe(url);
  expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(document.body.textContent).not.toContain("DemoPass");
  expect(document.querySelector('img[src="/integrations/zoom.svg"]')).toBeTruthy();
});

it("keeps a failed Zoom host on the booking instead of sending them to Google", () => {
  renderUI(<MeetAccess provider="zoom_managed" host write="failed" />, "en");
  expect(screen.getByText(/administrator to check/)).toBeTruthy();
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByRole("button", { name: "Check again" })).toBeTruthy();
});

it("never displays a hosted Zoom start link or credentials from a different provider", () => {
  renderUI(<MeetAccess provider="zoom_managed" url="https://zoom.us/s/123456789?zak=Demo" write="ok" />, "fa");
  expect(screen.queryByRole("link")).toBeNull();
  expect(document.body.textContent).not.toContain("Demo");
});

it("discards room details if a different provider now owns the booking", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json({
        status: "confirmed",
        location: { kind: "zoom", url: "https://zoom.us/j/123456789" },
      }),
    ),
  );
  renderUI(<MeetAccess provider="zoom_managed" write="pending" guestToken="old_link" />, "en");
  fireEvent.click(screen.getByRole("button"));
  await screen.findByText(/booking has changed/);
  expect(screen.queryByRole("link")).toBeNull();
});
