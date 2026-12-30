import { render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { beforeEach, expect, it, vi } from "vitest";
import en from "@/i18n/messages/en.json";
import fa from "@/i18n/messages/fa.json";
import EmbedPage from "./page";

const { pub, language } = vi.hoisted(() => ({ pub: vi.fn(), language: { value: "en" } }));
vi.mock("@/lib/pub", () => ({ pub }));
vi.mock("@/components/embed-resizer", () => ({ EmbedResizer: () => null }));
vi.mock("@/components/booking-flow", () => ({
  BookingFlow: ({ eventType, lang }: { eventType: { title: string }; lang: string }) => (
    <h2 lang={lang}>{eventType.title}</h2>
  ),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("not-found");
  },
}));
vi.mock("next-intl/server", () => ({
  setRequestLocale: (locale: string) => {
    language.value = locale;
  },
  getTranslations: async (namespace: "host" | "book") =>
    createTranslator({ locale: language.value, messages: language.value === "fa" ? fa : en, namespace }),
}));
const first = { id: "evt_intro", title: "Introduction", durations: [30], description: "Product hiring" };
const second = { id: "evt_panel", title: "Design panel", durations: [45, 60] };
const widget = { username: "cedar", event_slug: null };

function display(locale: string, appointment?: string | string[]) {
  return EmbedPage({
    params: Promise.resolve({ locale, id: "emb_explore" }),
    searchParams: Promise.resolve(appointment === undefined ? {} : { appointment }),
  });
}

function responses(config: object = widget, body: object = { event_types: [first, second] }) {
  pub.mockResolvedValueOnce({ status: 200, body: config }).mockResolvedValueOnce({ status: 200, body });
}
beforeEach(() => {
  pub.mockReset();
});

it.each(["fa", "en"])(
  "allows a guest to select the second of all published appointments and go back (%s)",
  async (locale) => {
    responses();
    const picker = render(await display(locale));
    const words = locale === "fa" ? fa : en;
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(words.host.chooseAppointment);
    expect(screen.getAllByRole("link")).toHaveLength(2);
    expect(screen.getByRole("link", { name: /Design panel/ }).getAttribute("href")).toBe("?appointment=evt_panel");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    picker.unmount();
    responses();
    render(await display(locale, second.id));
    expect(screen.getByRole("heading", { name: "Design panel" }).lang).toBe(locale);
    expect(screen.getByRole("link", { name: words.host.otherAppointments }).getAttribute("href")).toBe("?");
  },
);

it("does not fetch a hidden, removed or unrelated appointment by id", async () => {
  for (const appointment of ["evt_hidden", ["evt_intro", "evt_panel"]]) {
    responses();
    await expect(display("en", appointment)).rejects.toThrow("not-found");
  }
  expect(pub.mock.calls.map((row) => row[0])).toEqual([
    "embeds/emb_explore",
    "pages/cedar",
    "embeds/emb_explore",
    "pages/cedar",
  ]);
});
it("skips the picker if only one appointment is published", async () => {
  responses(widget, { event_types: [first] });
  render(await display("en"));
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByRole("heading", { name: first.title })).toBeTruthy();
});
it.each([
  ["cedar-labs", "teams/cedar-labs"],
  [undefined, "pages/cedar"],
])("keeps the direct appointment on its team or personal owner (%s)", async (team, route) => {
  responses({ ...widget, event_slug: "panel", team_slug: team }, second);
  render(await display("en", first.id));
  expect(pub).toHaveBeenLastCalledWith(route + "/event-types/panel");
  expect(screen.getByRole("heading", { name: second.title })).toBeTruthy();
});
