import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderUI } from "@/test/intl";
import { CommandField, CommandPalette, copilotLabel } from "./command-palette";
import { playbooks } from "./copilot-review";

const product = "vaght";
const core = "https://core.test/copilot";
const go = vi.fn();
const jump = (name: string) => screen.getByRole("button", { name });
const box = () => screen.getByRole("combobox");
const type = (value: string) => fireEvent.change(box(), { target: { value } });
const key = (value: string, isComposing = false) => fireEvent.keyDown(box(), { key: value, isComposing });
const list = [
  { href: "/a", label: "Inbox" },
  { href: "/b", label: "All activity" },
  { href: "/a", label: "Again" },
];

beforeEach(() => {
  go.mockClear();
  vi.spyOn(window, "open").mockReturnValue(null);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("traps focus, respects IME composition and restores focus to a keyboard opener", () => {
  renderUI(
    <>
      <CommandField locale="en" copilot={false} short />
      <CommandPalette product={product} links={list} locale="en" onNavigate={go} />
    </>,
    "en",
  );
  const opener = screen.getByRole("button", { name: /^Jump to…/ });
  expect(opener).toHaveAccessibleDescription("Jump to a page…");
  expect(opener).toHaveAttribute("aria-keyshortcuts", "Control+K Meta+K");
  opener.focus();
  fireEvent.keyDown(opener, { ctrlKey: true, key: "k" });
  expect(box()).toHaveFocus();
  expect(screen.getByRole("dialog")).toHaveAttribute("dir", "ltr");
  expect(screen.getAllByRole("option")).toHaveLength(2);
  const active = () => document.getElementById(box().getAttribute("aria-activedescendant")!);
  expect(active()).toHaveTextContent("Inbox");
  key("ArrowUp");
  expect(active()).toHaveTextContent("All activity");
  key("ArrowDown", true);
  key("Enter", true);
  key("Escape", true);
  expect(go).not.toHaveBeenCalled();
  expect(active()).toHaveTextContent("All activity");
  key("ArrowDown");
  expect(active()).toHaveTextContent("Inbox");
  key("Tab");
  const dismiss = jump("Close search");
  expect(dismiss).toHaveFocus();
  fireEvent.keyDown(dismiss, { key: "Tab", shiftKey: true });
  expect(box()).toHaveFocus();
  type("private draft");
  expect(screen.getByText(/Nothing matches/)).toBeVisible();
  expect(box()).not.toHaveAttribute("aria-activedescendant");
  key("Enter");
  expect(go).not.toHaveBeenCalled();
  type("aLL");
  key("Enter");
  expect(go).toHaveBeenCalledExactlyOnceWith("/b");
  expect(window.open).not.toHaveBeenCalled();
  expect(opener).toHaveFocus();
  fireEvent.click(opener);
  expect(box()).toHaveValue("");
  key("Escape");
  expect(opener).toHaveFocus();
});

it.each(["fa", "en"] as const)("opens only the selected, org-bound workflow from a typed %s filter", (lang) => {
  const title = lang === "fa" ? "جست‌وجوی کار یا صفحه…" : "Find a workflow or a page…";
  renderUI(
    <>
      <CommandField locale={lang} copilot compact />
      <CommandPalette locale={lang} org="org_example" product={product} url={core} links={list} onNavigate={go} />
    </>,
    lang,
  );
  // jsdom does not apply the phone media query that reveals the compact trigger.
  const compact = screen.getByLabelText(title);
  expect(compact).toHaveAttribute("aria-haspopup", "dialog");
  fireEvent.click(compact);
  expect(screen.getByRole("dialog")).toHaveAttribute("dir", lang === "fa" ? "rtl" : "ltr");
  type("draft@example.test");
  key("Enter");
  expect(window.open).not.toHaveBeenCalled();
  const plan = playbooks[1];
  type(plan[lang]);
  expect(window.open).not.toHaveBeenCalled();
  const choice = screen.getByRole("option", { name: plan[lang] });
  fireEvent.mouseEnter(choice);
  fireEvent.click(choice);
  expect(window.open).toHaveBeenCalledExactlyOnceWith(
    core + "?" + new URLSearchParams({ org: "org_example", lang, playbook: plan.id }),
    "_blank",
    "noopener,noreferrer",
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(go).not.toHaveBeenCalled();
});

it("exposes no workflow without a workspace, including after pointer dismissal", () => {
  renderUI(
    <>
      <CommandField locale="fa" copilot={false} />
      <CommandPalette locale="fa" product={product} url={core} links={list} />
    </>,
  );
  const opener = screen.getByRole("button", { name: /^رفتن به یک صفحه…/ });
  fireEvent.click(opener);
  expect(screen.queryByText(playbooks[0].fa)).toBeNull();
  fireEvent.mouseDown(screen.getByRole("dialog"));
  expect(box()).toHaveFocus();
  fireEvent.mouseDown(document.querySelector(".rcp-scrim")!);
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.keyDown(window, { metaKey: true, key: "k" });
  expect(box()).toHaveValue("");
  fireEvent.keyDown(window, { metaKey: true, key: "k" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(window.open).not.toHaveBeenCalled();
});

it("accepts the displayed Ctrl K shortcut on the Persian keyboard without interrupting composition", () => {
  renderUI(<CommandPalette locale="fa" product={product} links={list} />);
  const shortcut = { key: "ن", code: "KeyK", ctrlKey: true };
  fireEvent.keyDown(window, { ...shortcut, isComposing: true });
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.keyDown(window, shortcut);
  expect(box()).toHaveFocus();
  key("Escape");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it.each([true, false])("honors reduced motion (%s) without hiding the assistant label", (reduce) => {
  vi.useFakeTimers();
  const match = window.matchMedia("(prefers-reduced-motion: reduce)");
  vi.spyOn(window, "matchMedia").mockReturnValue({ ...match, matches: reduce });
  renderUI(<CommandField locale="en" copilot product={product} />, "en");
  const field = screen.getByRole("button", { name: /^Copilot/ });
  expect(field).toHaveAccessibleDescription("Find a workflow or a page…");
  expect(field).toHaveAccessibleName(/Ctrl K|⌘K/);
  expect(field).toHaveTextContent(playbooks[0].en);
  act(() => {
    vi.advanceTimersByTime(4250);
  });
  expect(field).toHaveTextContent(playbooks[reduce ? 0 : 1].en);
  expect(copilotLabel("fa")).toBe("دستیار رسانا");
  expect(copilotLabel("en")).toBe("Resana assistant");
});
