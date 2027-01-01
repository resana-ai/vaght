import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { MESSAGES, renderUI, translator } from "@/test/intl";
import ManagePage from "./page";
import ReschedulePage from "./reschedule/page";

const state = vi.hoisted(() => ({
  locale: "en" as "fa" | "en",
  pub: vi.fn(),
  redirect: vi.fn(() => {
    throw new Error("redirect");
  }),
}));
vi.mock("@/lib/pub", () => ({ pub: state.pub }));
vi.mock("@/components/booking-flow", () => ({ BookingFlow: () => <div data-testid="time-picker" /> }));
vi.mock("@/i18n/navigation", () => ({ Link: "a", useRouter: () => ({}), redirect: state.redirect }));
vi.mock("next-intl/server", () => ({
  setRequestLocale: (locale: "fa" | "en") => {
    state.locale = locale;
  },
  getTranslations: async (namespace: string) => translator(namespace, state.locale),
}));

beforeEach(() => {
  state.pub.mockReset();
  state.redirect.mockClear();
});

it.each([
  ["en", "guest"],
  ["fa", "host"],
  ["en", null],
] as const)("shows phone instructions on the management page in %s for caller %s", async (locale, caller) => {
  state.pub.mockResolvedValueOnce({
    status: 200,
    body: {
      id: "b",
      status: "confirmed",
      event_type: { title: "Interview" },
      display: { guest: "09:30" },
      host_time_zone: "Asia/Tehran",
      guest_time_zone: "Asia/Tehran",
      location: { kind: "phone", phone_by: caller },
      can_change: true,
      reschedules_left: 2,
    },
  });
  renderUI(await ManagePage({ params: Promise.resolve({ locale, token: "sample" }) }), locale);
  const { book, eventTypes, manage } = MESSAGES[locale];
  const instructions =
    caller === "host" ? eventTypes.hostCalls : caller === "guest" ? eventTypes.guestCalls : book.location.phone;
  expect(screen.getByText(instructions)).toBeVisible();
  expect(screen.queryByText(manage.linkLater)).toBeNull();
  expect(screen.getByRole("link", { name: MESSAGES[locale].link.reschedule })).toHaveAttribute(
    "href",
    "/b/sample/reschedule",
  );
});

function booking(canChange: boolean, left: number) {
  return {
    status: 200,
    body: {
      id: "b",
      status: "confirmed",
      event_type_id: "event",
      event_type: { title: "Interview", duration_min: 30 },
      display: { guest: "09:30" },
      host_time_zone: "Asia/Tehran",
      guest_time_zone: "Asia/Tehran",
      guest_calendar: "gregorian",
      location: { kind: "phone" },
      can_change: canChange,
      reschedules_left: left,
      proposal: { alternatives: ["2027-02-04T06:00:00Z"] },
    },
  };
}

it.each(["en", "fa"] as const)("allows cancellation but no fourth move in %s", async (locale) => {
  state.pub.mockResolvedValueOnce(booking(true, 0));
  renderUI(await ManagePage({ params: Promise.resolve({ locale, token: "sample" }) }), locale);
  const { link, manage } = MESSAGES[locale];
  expect(screen.queryByRole("link", { name: link.reschedule })).toBeNull();
  expect(screen.queryByRole("link", { name: manage.pickNew })).toBeNull();
  expect(screen.getByText(manage.proposalClosed)).toBeVisible();
  const exhausted = locale === "fa" ? "دیگر امکان جابه‌جایی ندارید" : "You cannot reschedule again";
  expect(screen.getByText(exhausted)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: link.cancel }));
  expect(await screen.findByRole("alertdialog")).toBeVisible();
});

it("stops offering remaining moves after the deadline", async () => {
  state.pub.mockResolvedValueOnce(booking(false, 1));
  renderUI(await ManagePage({ params: Promise.resolve({ locale: "en", token: "sample" }) }), "en");
  const { link, manage } = MESSAGES.en;
  expect(screen.getByText(link.contactHost)).toBeVisible();
  expect(screen.queryByRole("button", { name: link.cancel })).toBeNull();
  expect(screen.queryByRole("link", { name: manage.pickNew })).toBeNull();
  expect(screen.queryByText("You can reschedule once more")).toBeNull();
});

it.each([
  ["en", true, 0],
  ["fa", false, 1],
] as const)("returns an obsolete %s time-picker link to booking management", async (locale, canChange, left) => {
  state.pub.mockResolvedValueOnce(booking(canChange, left));
  await expect(ReschedulePage({ params: Promise.resolve({ locale, token: "sample" }) })).rejects.toThrow("redirect");
  expect(state.redirect).toHaveBeenCalledWith({ locale, href: "/b/sample" });
  expect(state.pub).toHaveBeenCalledTimes(1);
});

it("still offers the last permitted move and proposed times", async () => {
  const props = { params: Promise.resolve({ locale: "en", token: "sample" }) };
  state.pub
    .mockResolvedValueOnce(booking(true, 1))
    .mockResolvedValueOnce(booking(true, 1))
    .mockResolvedValueOnce({ status: 200, body: { id: "event" } });
  renderUI(await ManagePage(props), "en");
  expect(screen.getByRole("link", { name: MESSAGES.en.manage.pickNew })).toBeVisible();
  renderUI(await ReschedulePage(props), "en");
  expect(state.pub).toHaveBeenLastCalledWith("event-types/event");
  expect(screen.getByTestId("time-picker")).toBeVisible();
});
