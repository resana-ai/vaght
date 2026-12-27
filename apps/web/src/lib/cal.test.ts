import { describe, expect, it } from "vitest";
import {
  clock,
  dayTitle,
  digits,
  monthBounds,
  monthGrid,
  monthOf,
  monthTitle,
  shiftMonth,
  todayIn,
  weekdayOf,
} from "./cal";

describe("the booking calendar", () => {
  it("starts the week on Saturday", () => {
    expect(weekdayOf("2026-10-03")).toBe(0); // a Saturday
    expect(weekdayOf("2026-10-09")).toBe(6); // a Friday
  });

  it("names the Jalali month of a Gregorian day", () => {
    expect(monthOf("jalali", "2026-10-07")).toBe("1405-07"); // 15 Mehr 1405
    expect(monthOf("gregorian", "2026-10-07")).toBe("2026-10");
  });

  it("moves across year ends in both calendars", () => {
    expect(shiftMonth("1405-12", 1)).toBe("1406-01");
    expect(shiftMonth("2026-01", -1)).toBe("2025-12");
    expect(shiftMonth("1405-07", 0)).toBe("1405-07");
  });

  it("knows the length of Esfand in a leap year and in an ordinary one", () => {
    expect(monthBounds("jalali", "1403-12")).toEqual({ first: "2025-02-19", last: "2025-03-20" }); // 1403 is a leap year: 30 days
    expect(monthBounds("jalali", "1405-12")).toEqual({ first: "2027-02-20", last: "2027-03-20" });
    expect(monthBounds("gregorian", "2028-02")).toEqual({ first: "2028-02-01", last: "2028-02-29" });
  });

  it("lays a Jalali month out in weeks of seven that start on Saturday", () => {
    const grid = monthGrid("jalali", "1405-07");
    expect(grid.every((week) => week.length === 7)).toBe(true);
    const days = grid.flat();
    expect(days[0]?.iso && weekdayOf(days[0].iso)).toBe(0);
    const inMonth = days.filter((d) => d.inMonth);
    expect(inMonth).toHaveLength(30); // Mehr has 30 days
    expect(inMonth[0]?.day).toBe(1);
    expect(inMonth.at(-1)?.day).toBe(30);
    expect(inMonth[14]).toMatchObject({ iso: "2026-10-07", day: 15 });
  });

  it("lays a Gregorian month out with its own day numbers", () => {
    const inMonth = monthGrid("gregorian", "2026-10")
      .flat()
      .filter((d) => d.inMonth);
    expect(inMonth).toHaveLength(31);
    expect(inMonth[6]).toMatchObject({ iso: "2026-10-07", day: 7 });
  });

  it("titles months and days in the guest's language and digits", () => {
    expect(monthTitle("jalali", "1405-07", "fa")).toBe("مهر ۱۴۰۵");
    expect(monthTitle("gregorian", "2026-10", "en")).toBe("October 2026");
    expect(dayTitle("jalali", "2026-10-07", "fa")).toBe("چهارشنبه ۱۵ مهر");
    expect(dayTitle("gregorian", "2026-10-07", "en")).toBe("Wednesday 7 October");
  });

  it("writes Persian digits without a thousands separator for years and times", () => {
    expect(digits(1405, "fa")).toBe("۱۴۰۵");
    expect(digits("10:30", "en")).toBe("10:30");
  });

  it("shows the clock of a zone, not the browser's", () => {
    expect(clock("2026-10-07T07:00:00Z", "Asia/Tehran", "en")).toBe("10:30");
    expect(clock("2026-10-07T07:00:00Z", "America/Toronto", "en")).toBe("03:00");
    expect(clock("2026-10-07T07:00:00Z", "Asia/Tehran", "fa")).toBe("۱۰:۳۰");
  });

  it("says today in a zone (the date has already changed in Tehran)", () => {
    const now = new Date("2026-10-07T21:00:00Z");
    expect(todayIn("Asia/Tehran", now)).toBe("2026-10-08");
    expect(todayIn("America/Toronto", now)).toBe("2026-10-07");
  });
});
