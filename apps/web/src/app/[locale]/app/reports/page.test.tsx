import { render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { beforeEach, expect, it, vi } from "vitest";
import en from "@/i18n/messages/en.json";
import { ApiError } from "@/lib/v";
import ReportsPage from "./page";

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("@/lib/v", async (original) => ({ ...(await original<object>()), get }));
vi.mock("@/lib/session", () => ({ getMe: async () => ({ can_coordinate: true }) }));
vi.mock("./actions", () => ({ startExport: async () => undefined }));
vi.mock("@/components/action-form", () => ({
  ActionButton: ({ children }: { children: React.ReactNode }) => <button type="button">{children}</button>,
}));
vi.mock("@/components/product-figure", () => ({ ProductFigure: () => null }));
vi.mock("@/i18n/navigation", () => ({
  Link: ({ children }: { children: React.ReactNode }) => <a href="#link">{children}</a>,
}));
vi.mock("next-intl/server", () => ({
  setRequestLocale: () => undefined,
  getTranslations: async (namespace: "reports") => createTranslator({ locale: "en", messages: en, namespace }),
}));

const overview = {
  total: 0,
  by_status: {},
  by_source: {},
  by_event_type: [],
  over_time: [],
  lead_time_hours: { median: null },
  conversion: null,
  cancellation_rate: null,
  no_show_rate: null,
  page_views: 0,
};
let team: () => Promise<unknown>;
beforeEach(() => {
  get.mockImplementation(async (path: string) => {
    if (path.endsWith("/overview")) return overview;
    if (path.endsWith("/reminders")) return { channels: [], fell_back: 0, sms_sent: 0 };
    return team();
  });
});
const page = () => ReportsPage({ params: Promise.resolve({ locale: "en" }), searchParams: Promise.resolve({}) });

it("says so when the team report cannot be loaded", async () => {
  team = () => Promise.reject(new ApiError(503));
  render(await page());
  expect(screen.getByText(en.reports.teamFailed)).toBeInTheDocument();
});

it.each([402, 403])("says nothing when the team report is not part of the plan or role (%i)", async (status) => {
  team = () => Promise.reject(new ApiError(status));
  render(await page());
  expect(screen.queryByText(en.reports.teamFailed)).toBeNull();
});

it("lets the way to the sign-in page through", async () => {
  team = () => Promise.reject(new Error("NEXT_REDIRECT"));
  await expect(page()).rejects.toThrow("NEXT_REDIRECT");
});

it("shows a historical report if the upcoming count alone fails", async () => {
  team = async () => ({ members: [], pools: [] });
  get
    .mockResolvedValueOnce(overview)
    .mockResolvedValueOnce({ channels: [], fell_back: 0, sms_sent: 0 })
    .mockRejectedValueOnce(new ApiError(503));
  render(await page());
  expect(screen.getByText(en.reports.upcomingFailed)).toBeInTheDocument();
  expect(screen.getByText(en.reports.empty)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en.reports.exportCsv })).toBeEnabled();
});

it("uses one cutoff for the chart, reminders, team and upcoming meetings", async () => {
  team = async () => ({ members: [], pools: [] });
  get.mockClear();
  render(
    await ReportsPage({
      params: Promise.resolve({ locale: "en" }),
      searchParams: Promise.resolve({ days: "7", group: "month", cal: "jalali" }),
    }),
  );
  const { from, to } = get.mock.calls[0]![1] as { from: string; to: string };
  expect(Date.parse(to) - Date.parse(from)).toEqual(7 * 86400000);
  expect(get).toHaveBeenCalledWith("/v1/reports/overview", { from, to, cal: "jalali", group_by: "month" });
  expect(get).toHaveBeenCalledWith("/v1/reports/reminders", { from, to });
  expect(get).toHaveBeenCalledWith("/v1/reports/team", { from, to });
  expect(get).toHaveBeenCalledWith("/v1/reports/overview", expect.objectContaining({ from: to }));
});
