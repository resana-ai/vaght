import { beforeEach, expect, it, vi } from "vitest";
import { translator } from "@/test/intl";
import { explain } from "./availability/actions";
import { rescheduleBooking } from "./bookings/actions";

const call = vi.hoisted(() => vi.fn());
let locale: "en" | "fa" = "en";
vi.mock("@/lib/v", () => ({ call }));
vi.mock("next/cache", () => ({ refresh: vi.fn() }));
vi.mock("next-intl/server", () => ({ getTranslations: async (ns: string) => translator(ns, locale) }));

beforeEach(() => {
  call.mockReset().mockResolvedValue({ ok: true, status: 200, data: { offered: true, reasons: [] } });
});

function request(tz: string, start: string) {
  const form = new FormData();
  form.set("tz", tz);
  form.set("start", start);
  form.set("id", "b_1");
  form.set("event_type_id", "evt_1");
  form.set("_idem", "same-attempt");
  return form;
}

it.each([
  ["en", "Europe/Berlin", "2027-03-28T02:30"],
  ["fa", "America/Toronto", "2027-03-14T02:30"],
] as const)("never substitutes a different time during the spring jump (%s)", async (language, zone, local) => {
  locale = language;
  const form = request(zone, local);
  for (const action of [rescheduleBooking, explain]) {
    const result = await action(form);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error.status).toBe(422);
      expect(result.error.fields?.start).toMatch(language === "fa" ? /زمان|ساعت/ : /time/i);
    }
  }
  expect(call).not.toHaveBeenCalled();
  expect(form.get("start")).toBe(local);
});

it.each([
  ["Europe/Berlin", "2027-03-28T01:55", "2027-03-28T00:55:00Z"],
  ["Europe/Berlin", "2027-03-28T03:00", "2027-03-28T01:00:00Z"],
  ["America/Toronto", "2027-03-14T03:00", "2027-03-14T07:00:00Z"],
  ["Asia/Tehran", "2027-03-28T02:30", "2027-03-27T23:00:00Z"],
])("checks and reschedules the same instant for %s %s", async (zone, local, start) => {
  const form = request(zone, local);
  await explain(form);
  await rescheduleBooking(form);
  expect(call).toHaveBeenNthCalledWith(1, "GET", "/v1/availability/explain", {
    query: { event_type_id: "evt_1", start },
  });
  expect(call).toHaveBeenNthCalledWith(2, "POST", "/v1/bookings/b_1/reschedule", {
    body: { start },
    headers: { "Idempotency-Key": "same-attempt" },
  });
});
