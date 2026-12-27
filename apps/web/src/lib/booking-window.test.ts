import { expect, it } from "vitest";
import { bookingWindow } from "./booking-window";

const booking = { start: "2027-01-02T10:00:00+03:30", end: "2027-01-02T11:00:00+03:30" };
const start = Date.parse(booking.start);
const close = Date.parse(booking.end) + 48 * 3600_000;
const at = (status: string, now: number) => bookingWindow({ ...booking, status }, now);

it("closes unanswered requests at the start and never offers attendance before approval", () => {
  expect(at("pending_approval", start - 1)).toMatchObject({ upcoming: true, expired: false, attendance: false });
  expect(at("pending_approval", start)).toMatchObject({ upcoming: false, expired: true, attendance: false });
  expect(at("confirmed", start - 1).attendance).toBe(false);
  expect(at("confirmed", start).attendance).toBe(true);
});

it("keeps the five-minute grace period and the 48-hour correction window", () => {
  expect(at("confirmed", start + 299_999).noShow).toBe(false);
  expect(at("confirmed", start + 300_000).noShow).toBe(true);
  expect(at("completed", close).noShow).toBe(true);
  expect(at("completed", close + 1).noShow).toBe(false);
  expect(at("no_show", close).undo).toBe(true);
  expect(at("no_show", close + 1).undo).toBe(false);
});
