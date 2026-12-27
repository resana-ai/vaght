import { describe, expect, it } from "vitest";
import { bookingTime, formatter } from "./format";

describe("display formatters", () => {
  it("writes Persian digits and Toman in Persian", () => {
    const f = formatter("fa");
    expect(f.number(1234)).toBe("۱٬۲۳۴");
    expect(f.money({ amount: 15_000_000 })).toContain("۱٬۵۰۰٬۰۰۰");
    expect(f.digits("09351112233")).toBe("۰۹۳۵۱۱۱۲۲۳۳");
    expect(f.list(["الف", null, "ب"])).toBe("الف، ب");
  });

  it("writes Latin digits in English", () => {
    const f = formatter("en");
    expect(f.number(1234)).toBe("1,234");
    expect(f.list(["a", undefined, "b"])).toBe("a, b");
    expect(f.locale).toBe("en");
  });

  it("shows a dash for what is missing", () => {
    const f = formatter("fa");
    expect(f.money(null)).toBe("—");
    expect(f.date(null)).toBe("—");
    expect(f.dateTime(undefined)).toBe("—");
    expect(f.time("")).toBe("—");
    expect(f.percent(undefined)).toBe("—");
  });

  it("shows Jalali dates to a Persian reader and Gregorian ones to an English reader", () => {
    expect(formatter("fa").date("2026-10-07T07:00:00Z")).toContain("۱۴۰۵");
    expect(formatter("en").date("2026-10-07T07:00:00Z")).toContain("2026");
  });

  it("lets the host choose the other calendar and a zone of their own", () => {
    expect(formatter("en", { cal: "jalali" }).date("2026-10-07T07:00:00Z")).toContain("1405");
    expect(formatter("fa", { cal: "gregorian" }).date("2026-10-07T07:00:00Z")).toContain("۲۰۲۶");
    expect(formatter("en", { tz: "Europe/Berlin" }).time("2026-10-07T07:00:00Z")).toBe("09:00");
    expect(formatter("en").time("2026-10-07T07:00:00Z")).toBe("10:30");
  });

  it("prefers the instant, falls back to the API's text", () => {
    const f = formatter("en");
    expect(bookingTime({ starts_at: "2026-10-07T07:00:00Z" }, f)).toContain("2026");
    expect(bookingTime({ display: "چهارشنبه" }, f)).toBe("چهارشنبه");
    expect(bookingTime({}, f)).toBe("—");
  });
});
