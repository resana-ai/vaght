import { render, screen } from "@testing-library/react";
import { createTranslator, NextIntlClientProvider } from "next-intl";
import { expect, it, vi } from "vitest";
import en from "@/i18n/messages/en.json";
import fa from "@/i18n/messages/fa.json";
import { formatter } from "@/lib/format";
import EventTypePage from "./page";

const { get, getMe, language } = vi.hoisted(() => ({
  get: vi.fn(),
  getMe: vi.fn(),
  language: { current: "en" },
}));
vi.mock("@/lib/v", () => ({ get }));
vi.mock("@/lib/session", () => ({ getMe, meetingAccess: async () => ({}) }));
vi.mock("../actions", () => ({ duplicateEventType: vi.fn(), setStatus: vi.fn(), updateEventType: vi.fn() }));
vi.mock("../event-type-form", () => ({ EventTypeForm: () => null }));
vi.mock("@/components/action-form", () => ({ ActionButton: () => null }));
vi.mock("next-intl/server", () => ({
  setRequestLocale: (locale: string) => {
    language.current = locale;
  },
  getTranslations: async (namespace: "eventTypes") =>
    createTranslator({
      locale: language.current,
      messages: language.current === "fa" ? fa : en,
      namespace,
    }),
}));

it.each(["fa", "en"])(
  "shows both sides of a daylight-saving change in the host's selected time zone and calendar (%s)",
  async (locale) => {
    const zone = "America/New_York";
    const calendar = locale === "en" ? "jalali" : "gregorian";
    const slots = ["2026-03-06T16:00:00Z", "2026-03-09T15:00:00Z"];
    getMe.mockResolvedValue({ host: { username: "cedarworks", time_zone: zone, calendar_system: calendar } });
    get.mockImplementation(async (path: string) =>
      path === "/v1/schedules"
        ? { items: [] }
        : {
            id: "portfolio",
            slug: "portfolio",
            owner: "host",
            status: "active",
            title: "Portfolio",
            preview: { next_slots: slots },
          },
    );
    const page = await EventTypePage({ params: Promise.resolve({ id: "portfolio", locale }) });
    render(
      <NextIntlClientProvider locale={locale} messages={locale === "fa" ? fa : en} timeZone={zone}>
        {page}
      </NextIntlClientProvider>,
    );
    const listPath = locale === "en" ? "/en/app/event-types" : "/app/event-types";
    expect(screen.getByRole("navigation").querySelector("a")).toHaveAttribute("href", listPath);
    const f = formatter(locale, { tz: zone, cal: calendar });
    for (const slot of slots) {
      expect(screen.getByText(f.dateTime(slot))).toBeVisible();
      expect(screen.queryByText(formatter(locale).dateTime(slot))).toBeNull();
    }
    expect(screen.getByText(zone)).toBeVisible();
  },
);
