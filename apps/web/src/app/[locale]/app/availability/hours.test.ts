import { beforeEach, expect, it, vi } from "vitest";
import { MESSAGES, translator } from "@/test/intl";
import { addOverride, saveSchedule } from "./actions";

const state = vi.hoisted(() => ({ locale: "en" as "fa" | "en", call: vi.fn(), refresh: vi.fn() }));
vi.mock("@/lib/v", () => ({ call: state.call, ifMatch: (version: number) => ({ version }) }));
vi.mock("next/cache", () => ({ refresh: state.refresh }));
vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: string) => translator(namespace, state.locale),
}));

beforeEach(() => {
  state.locale = "en";
  state.call.mockReset().mockResolvedValue({ ok: true, status: 200, data: {} });
  state.refresh.mockClear();
});

function schedule() {
  const form = new FormData();
  form.set("id", "week");
  form.set("version", "4");
  form.set("day_sat", "09:00-12:00");
  form.set("day_sun", "");
  return form;
}

function override(kind: string, hours: string) {
  const form = new FormData();
  form.set("schedule_id", "week");
  form.set("date", "2027-01-03");
  form.set("kind", kind);
  form.set("intervals", hours);
  return form;
}

it.each([
  "09:00-12:00, 14:30-",
  "before 09:00-12:00",
  "09:00-12:00 14:00-17:00",
  "09:00-12:00, ,14:00-17:00",
  "09:60-11:00",
  "16:00-24:01",
  "22:00-06:00",
  "09:00-09:00",
])("keeps the saved week intact if Wednesday contains %s", async (hours) => {
  const form = schedule();
  form.set("day_wed", hours);
  const result = await saveSchedule(form);
  expect(result).toMatchObject({
    ok: false,
    error: { status: 422, fields: { day_wed: expect.stringContaining("Wednesday") } },
  });
  expect(state.call).not.toHaveBeenCalled();
  expect(state.refresh).not.toHaveBeenCalled();
});

it("accepts corrected Persian and Arabic digits, midnight as an end, and intentionally blank days", async () => {
  state.locale = "fa";
  const form = schedule();
  form.set("day_sat", "۹:۰۰-۱۲:۰۰، تا ظهر");
  expect(await saveSchedule(form)).toMatchObject({
    ok: false,
    error: { fields: { day_sat: expect.stringContaining(MESSAGES.fa.availability.days.sat) } },
  });
  form.set("day_sat", "۹:۰۰-۱۲:۰۰، ١٣:٣٠–٢٤:٠٠");
  form.set("day_mon", "0:00 - 1:00");
  expect(await saveSchedule(form)).toMatchObject({ ok: true });
  expect(state.call).toHaveBeenCalledTimes(1);
  expect(state.call).toHaveBeenCalledWith("PATCH", "/v1/schedules/week", {
    headers: { version: 4 },
    body: expect.objectContaining({
      rules: [
        { weekday: 0, start: "09:00", end: "12:00" },
        { weekday: 0, start: "13:30", end: "24:00" },
        { weekday: 2, start: "00:00", end: "01:00" },
      ],
    }),
  });
});

it.each([
  ["closed", "۱۰:۰۰-"],
  ["closed", "10:00-12:00، 14:00"],
  ["add", " "],
  ["replace", ""],
  ["replace", "09:00-15:00."],
] as const)("rejects incomplete %s hours '%s' without saving a different override", async (kind, hours) => {
  state.locale = "fa";
  expect(await addOverride(override(kind, hours))).toMatchObject({
    ok: false,
    error: { status: 422, fields: { intervals: expect.stringContaining(MESSAGES.fa.availability.overrideHours) } },
  });
  expect(state.call).not.toHaveBeenCalled();
});

it("distinguishes a partial closure in Persian from an explicit whole-day closure", async () => {
  state.locale = "fa";
  await addOverride(override("closed", "۹:۳۰-۱۰:۰۰، ١١:٠٠-١١:٣٠"));
  await addOverride(override("closed", "  "));
  const url = "/v1/schedules/week/overrides/2027-01-03";
  expect(state.call).toHaveBeenNthCalledWith(1, "PUT", url, {
    body: {
      kind: "closed",
      intervals: [
        { start: "09:30", end: "10:00" },
        { start: "11:00", end: "11:30" },
      ],
      note: null,
    },
  });
  expect(state.call).toHaveBeenNthCalledWith(2, "PUT", url, {
    body: { kind: "closed", intervals: [], note: null },
  });
});
