import { beforeEach, expect, it, vi } from "vitest";
import { createEventType, duplicateEventType } from "./event-types/actions";
import { createPage } from "./onboarding/actions";

const { call, redirect } = vi.hoisted(() => ({ call: vi.fn(), redirect: vi.fn() }));
let language = "fa";
vi.mock("@/lib/v", () => ({ call }));
vi.mock("next/navigation", () => ({ redirect }));
vi.mock("next-intl/server", () => ({ getLocale: async () => language }));
vi.mock("next/cache", () => ({ refresh: vi.fn() }));

beforeEach(() => vi.clearAllMocks());

it.each(["fa", "en"])("keeps %s through setup and the first edits to a meeting type", async (locale) => {
  language = locale;
  const prefix = locale === "en" ? "/en" : "";
  const form = new FormData();
  form.set("locale", locale);
  form.set("time_zone", "Europe/Berlin");
  form.set("kind", "intro");
  form.set("username", "cedar");
  form.set("display_name", "Cedar");
  call.mockResolvedValueOnce({ ok: true }).mockResolvedValueOnce({ ok: true });
  await createPage(form);
  expect(call).toHaveBeenNthCalledWith(1, "POST", "/v1/host", {
    body: expect.objectContaining({ locale, time_zone: "Europe/Berlin" }),
  });
  expect(call).toHaveBeenNthCalledWith(2, "POST", "/v1/event-types", {
    body: expect.objectContaining({
      locations: [{ kind: "phone", label: locale === "en" ? "Phone call" : "تماس تلفنی", phone_by: "host" }],
    }),
  });
  expect(redirect).toHaveBeenCalledExactlyOnceWith(prefix + "/app");

  const draft = new FormData();
  draft.set("title", "Portfolio");
  draft.set("slug", "portfolio");
  call.mockResolvedValueOnce({ ok: true, data: { id: "evt_1" } });
  await createEventType(draft);
  expect(redirect).toHaveBeenNthCalledWith(2, prefix + "/app/event-types/evt_1");
  draft.set("id", "evt_1");
  call.mockResolvedValueOnce({ ok: true, data: { id: "evt_2" } });
  await duplicateEventType(draft);
  expect(redirect).toHaveBeenNthCalledWith(3, prefix + "/app/event-types/evt_2");
});
