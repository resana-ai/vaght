import { expect, it } from "vitest";
import { bookingQuery } from "./booking-query";

const now = "2026-12-29T09:00:00.000Z";

it("keeps meetings with unrecorded attendance and payment visible across the start boundary", () => {
  const future = bookingQuery({}, now);
  const past = bookingQuery({ status: "past" }, now);
  expect(future.query).toMatchObject({ from: now, sort: "start", scope: "mine" });
  expect(past.query).toMatchObject({ to: now, sort: "-start" });
  for (const state of ["confirmed", "pending_approval", "pending_payment"]) {
    expect(future.query.status.split(",")).toContain(state);
    expect(past.query.status.split(",")).toContain(state);
  }
  expect(past.query.status.split(",")).toEqual(expect.arrayContaining(["completed", "no_show"]));
  const closed = bookingQuery({ status: "cancelled" }, now);
  expect(closed.query.status.split(",")).toEqual(["cancelled", "rescheduled", "expired"]);
  expect(closed.query).not.toHaveProperty("from");
  expect(closed.query).not.toHaveProperty("to");
});

it("starts a fresh page in another scope without dropping a Persian search or forwarding unknown fields", () => {
  const fields = { q: "جلسه", max_minutes: "30", location: "jitsi", conflict: "false", sort: "duration" };
  const cursor = "x".repeat(1250);
  const team = bookingQuery({ ...fields, status: "past", scope: "team", cursor, unknown: "value" }, now);
  expect(team.query).toMatchObject({ ...fields, cursor, to: now });
  expect(team.tab).toEqual({ ...fields, status: "past", scope: "team" });
  const mine = bookingQuery({ ...team.tab, scope: "mine" }, now);
  expect(mine.query).toMatchObject({ ...fields, scope: "mine" });
  expect(mine.query).not.toHaveProperty("cursor");
});
