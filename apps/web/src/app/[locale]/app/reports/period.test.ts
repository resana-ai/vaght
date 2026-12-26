import { expect, it } from "vitest";
import { reportPeriod } from "./period";

const instant = Date.parse("2026-10-01T11:47:59.123Z");

it("rounds to the visible minute and keeps upcoming bookings separate", () => {
  const period = reportPeriod({ group: "year", days: "-15", cal: "other" }, "jalali", instant);
  expect(period.fields).toEqual({
    from: "2026-07-03T11:47:00.000Z",
    to: "2026-10-01T11:47:00.000Z",
    group_by: "week",
    cal: "jalali",
  });
  expect(period.until).toBe("2026-10-31T11:47:00.000Z");
});

it.each(["7", "30", "90"])("keeps the selected %s-day interval and calendar", (days) => {
  const { fields, from, to } = reportPeriod({ days, group: "month", cal: "gregorian" }, "jalali", instant);
  expect(fields).toEqual({ from, to, group_by: "month", cal: "gregorian" });
  expect(Date.parse(to) - Date.parse(from)).toBe(Number(days) * 86400000);
});
