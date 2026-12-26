import { render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { expect, it, vi } from "vitest";
import en from "@/i18n/messages/en.json";
import fa from "@/i18n/messages/fa.json";
import CoveragePage from "./page";

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("@/lib/v", () => ({ get }));
vi.mock("@/app/[locale]/app/bookings/actions", () => ({ reassign: vi.fn() }));
vi.mock("@/components/action-form", () => ({
  ActionForm: ({ children }: { children: React.ReactNode }) => <form>{children}</form>,
  SubmitButton: ({ children }: { children: React.ReactNode }) => <button>{children}</button>,
}));
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));
let locale = "en";
vi.mock("next-intl/server", () => ({
  setRequestLocale: (language: string) => {
    locale = language;
  },
  getTranslations: async (namespace: "team") =>
    createTranslator({
      locale,
      messages: locale === "en" ? en : fa,
      namespace,
    }),
}));
const props = (locale: string) => ({
  params: Promise.resolve({ locale, pool: "pool_1", host: "hst_1" }),
  searchParams: Promise.resolve({ cursor: "cursor-1" }),
});
const available = { host_id: "hst_2", name: "Kim", available: true };
const busy = { host_id: "hst_3", name: "Lara", available: false };
const booking = {
  kind: "team",
  title: "Interview",
  booking_id: "bkg_1",
  version: 7,
  start: "2026-10-03T08:00Z",
  end: "2026-10-03T09:00Z",
  can_reassign: true,
  candidates: [available, busy],
};
const unresolved = [
  { ...booking, booking_id: "bkg_2", candidates: [busy] },
  {
    ...booking,
    kind: "personal",
    title: null,
    booking_id: null,
    start: "2026-10-03T12:00Z",
    can_reassign: false,
    candidates: [],
  },
];
const page = {
  zone: "Asia/Tehran",
  until: "2026-10-05T00:00Z",
  host: "John",
  items: [booking, ...unresolved],
  next_cursor: "next=",
};

it.each(["fa", "en"])("only offers eligible replacements and retains unresolved reviews in %s", async (language) => {
  const t = (language === "en" ? en : fa).team;
  get.mockResolvedValueOnce(page);
  const { container, rerender } = render(await CoveragePage(props(language)));
  expect(get).toHaveBeenCalledWith("/v1/pools/pool_1/members/hst_1/coverage", { cursor: "cursor-1" });
  expect(screen.getAllByText(t.coverageBusy)).toHaveLength(2);
  expect(screen.getByText(t.personal)).toBeInTheDocument();
  expect(screen.getByRole("option", { name: "Kim" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: "Lara" })).toBeNull();
  expect(screen.getByRole("combobox")).toBeRequired();
  expect(screen.getByRole("combobox")).toHaveValue("");
  expect(container.querySelector('[name="expected_version"]')).toHaveValue("7");
  expect(container.querySelector('[name="coverage_pool_id"]')).toHaveValue("pool_1");
  expect(screen.getByRole("link", { name: t.coverageNext })).toHaveAttribute(
    "href",
    "/app/team/pools/pool_1/leave-review/hst_1?cursor=next%3D",
  );
  get.mockResolvedValueOnce({
    ...page,
    items: unresolved,
    next_cursor: null,
  });
  rerender(await CoveragePage(props(language)));
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(screen.getByText("Interview")).toBeInTheDocument();
  expect(screen.getByText(t.personal)).toBeInTheDocument();
  expect(screen.getByText(t.coverageFirst)).toBeInTheDocument();
});
