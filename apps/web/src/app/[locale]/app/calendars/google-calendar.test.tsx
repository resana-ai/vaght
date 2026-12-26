import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { renderUI } from "@/test/intl";
import type { CalendarLink } from "@/lib/types";
import { CalendarRow, GoogleSetup } from "./calendars";

const actions = vi.hoisted(() => ({
  connectCalendar: vi.fn(),
  resync: vi.fn(),
  setRole: vi.fn(),
  disconnect: vi.fn(),
  createFeed: vi.fn(),
  addTestEvent: vi.fn(),
  revokeFeed: vi.fn(),
}));
vi.mock("./actions", () => actions);
beforeEach(() => {
  vi.clearAllMocks();
  actions.resync.mockResolvedValue({ ok: true });
  actions.connectCalendar.mockResolvedValue({ ok: true });
});

const link: CalendarLink = {
  id: "cal_sample",
  provider: "google",
  status: "active",
  label: "Primary",
  check_conflicts: true,
  scope_level: "freebusy",
  write_target: false,
  last_synced_at: null,
  last_error: null,
};

it("requires an explicit choice to request event creation", async () => {
  renderUI(<GoogleSetup links={[]} enabled />, "en");
  const options = screen.getAllByRole("radio") as HTMLInputElement[];
  expect(options[0]?.checked).toBe(true);
  expect(options[1]?.checked).toBe(false);
  fireEvent.click(options[1]!);
  fireEvent.click(screen.getByRole("button", { name: /Connect through Resana/ }));
  await waitFor(() => expect(actions.connectCalendar).toHaveBeenCalledTimes(1));
  const form = actions.connectCalendar.mock.calls[0]![0] as FormData;
  expect(form.get("provider")).toBe("google");
  expect(form.get("write")).toBe("true");
  expect(form.has("connection_id")).toBe(false);
  expect(form.has("return_to")).toBe(false);
});

it("does not offer connection controls while Google is disabled", () => {
  renderUI(<GoogleSetup links={[]} enabled={false} />, "fa");
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.queryByRole("radio")).toBeNull();
});

it("checks a pending grant once on return without setting permissions", async () => {
  actions.resync.mockResolvedValue({ ok: true, data: { status: "revoked" } });
  renderUI(<GoogleSetup links={[{ ...link, status: "pending" }]} enabled />, "en");
  await screen.findByText(/access was revoked/);
  await waitFor(() => expect(actions.resync).toHaveBeenCalledTimes(1));
  const form = actions.resync.mock.calls[0]![0] as FormData;
  expect(form.get("id")).toBe(link.id);
  expect(actions.setRole).not.toHaveBeenCalled();
  expect(screen.queryByRole("switch")).toBeNull();
});

it("an active free/busy permission cannot be silently upgraded to write", () => {
  const view = renderUI(
    <ul>
      <CalendarRow link={link} locale="en" testCalendar={false} />
    </ul>,
    "en",
  );
  expect(view.container.querySelector('[name="write_target_set"]')).toBeNull();
  expect(view.container.querySelector('[name="check_conflicts_set"]')).not.toBeNull();
  expect(actions.resync).not.toHaveBeenCalled();
});

it("shows an explicit reconnection path after expired access survives reload", () => {
  renderUI(<GoogleSetup links={[]} enabled recovery={{ label: "Interview team", last_synced_at: null }} />, "en");
  expect(screen.getByText(/Interview team/)).toBeInTheDocument();
  expect(screen.getByText(/Google access has ended/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Reconnect/ })).toBeInTheDocument();
  expect(actions.connectCalendar).not.toHaveBeenCalled();
});

it("does not offer Meet readiness after a failed read even if the grant remains active", () => {
  const failed = {
    ...link,
    write_target: true,
    scope_level: "events",
    last_error: "secret marker",
    last_synced_at: "2026-10-02T06:00:00Z",
  };
  renderUI(
    <>
      <GoogleSetup links={[failed]} enabled />
      <ul>
        <CalendarRow link={failed} locale="en" testCalendar={false} />
      </ul>
    </>,
    "en",
  );
  expect(screen.queryByText(/Meet links are created in your calendar/)).toBeNull();
  expect(screen.getAllByText(/Availability check failed/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/secret marker/)).toBeNull();
  expect(screen.getByRole("button", { name: /Test connection/ })).toBeInTheDocument();
});
