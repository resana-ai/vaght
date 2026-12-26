import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

let search = "";
const router = { push: vi.fn(), replace: vi.fn() };
vi.mock("next/navigation", () => ({
  usePathname: () => "/en/list",
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(search),
}));

import { ListFilters, wholeNumber } from "./list-filters";

const bar = (total = 3) => (
  <ListFilters
    fa={false}
    title="Find"
    search="Title"
    total={total}
    selects={[{ name: "status", label: "Status", options: [{ value: "open", label: "Open" }] }]}
    maximum={{ name: "max_minutes", label: "Max minutes" }}
    sorts={[
      { value: "-created", label: "Newest" },
      { value: "title", label: "Title A to Z" },
    ]}
  >
    <p>rows</p>
  </ListFilters>
);

beforeEach(() => {
  vi.useFakeTimers();
  search = "";
  router.push.mockClear();
  router.replace.mockClear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});
const value = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;

it("does not navigate while the input method is composing a search", () => {
  search = "scope=team&cursor=abc";
  render(bar());
  const field = screen.getByLabelText("Title");
  fireEvent.change(field, { target: { value: "prefix" } });
  fireEvent.compositionStart(field);
  fireEvent.change(field, { target: { value: "نر" } });
  act(() => void vi.advanceTimersByTime(600));
  fireEvent.submit(screen.getByRole("search"));
  expect(value("Title")).toBe("نر");
  expect(router.replace).not.toHaveBeenCalled();
  expect(router.push).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: "نرم" } });
  fireEvent.compositionEnd(field);
  act(() => void vi.advanceTimersByTime(450));
  expect(router.replace).toHaveBeenCalledTimes(1);
  expect(router.replace).toHaveBeenCalledWith("/en/list?scope=team&q=%D9%86%D8%B1%D9%85", { scroll: false });
});

it("does not send the partial word through another filter", () => {
  search = "q=old&cursor=abc";
  render(bar());
  const field = screen.getByLabelText("Title");
  fireEvent.compositionStart(field);
  fireEvent.change(field, { target: { value: "unfinished" } });
  fireEvent.change(screen.getByLabelText("Status"), { target: { value: "open" } });
  expect(router.push).toHaveBeenCalledWith("/en/list?q=old&status=open", { scroll: false });
  fireEvent.compositionEnd(field);
  act(() => void vi.advanceTimersByTime(450));
  expect(router.replace).toHaveBeenCalledWith("/en/list?q=unfinished&status=open", { scroll: false });
});

it("writes the typed words into the address after a pause and starts at the first page", () => {
  search = "cursor=abc&scope=team";
  render(bar());
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "نرم" } });
  expect(router.replace).not.toHaveBeenCalled();
  act(() => void vi.advanceTimersByTime(450));
  expect(router.replace).toHaveBeenCalledWith("/en/list?scope=team&q=%D9%86%D8%B1%D9%85", { scroll: false });
});

it("combines filters, order and a Persian number with what is already chosen", () => {
  search = "q=a&status=open";
  render(bar());
  fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "title" } });
  expect(router.push).toHaveBeenLastCalledWith("/en/list?q=a&status=open&sort=title", { scroll: false });
  fireEvent.change(screen.getByLabelText("Max minutes"), { target: { value: "۱٬۲۰" } });
  fireEvent.blur(screen.getByLabelText("Max minutes"));
  expect(router.push).toHaveBeenLastCalledWith("/en/list?q=a&status=open&sort=title&max_minutes=120", {
    scroll: false,
  });
});

it("shows what the address says, also after back, and clears its own fields only", () => {
  search = "q=a&status=open&tab=past";
  const { rerender } = render(bar());
  expect(value("Title")).toBe("a");
  expect(value("Status")).toBe("open");
  search = "q=b&tab=past";
  rerender(bar());
  expect(value("Title")).toBe("b");
  fireEvent.click(screen.getByRole("button", { name: "Clear all" }));
  expect(router.push).toHaveBeenLastCalledWith("/en/list?tab=past", { scroll: false });
});

it("says how many there are and what to do when nothing matches", () => {
  search = "q=zzz";
  render(bar(0));
  expect(screen.getByTestId("list-total").textContent).toBe("0 found");
  expect(screen.queryByText(/Try fewer words/)).not.toBeNull();
  expect(screen.queryByText("rows")).toBeNull();
});

it("refuses a text as a number without leaving the page", () => {
  render(bar());
  fireEvent.change(screen.getByLabelText("Max minutes"), { target: { value: "abc" } });
  fireEvent.blur(screen.getByLabelText("Max minutes"));
  expect(screen.queryByRole("alert")).not.toBeNull();
  expect(router.push).not.toHaveBeenCalled();
  expect(wholeNumber("-1")).toBeNull();
});

it("keeps the pending search when choosing a filter before debounce", () => {
  search = "tab=mine&cursor=abc";
  render(bar());
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: " job " } });
  fireEvent.change(screen.getByLabelText("Status"), { target: { value: "open" } });
  act(() => void vi.advanceTimersByTime(450));
  expect(router.push).toHaveBeenCalledWith("/en/list?tab=mine&status=open&q=job", { scroll: false });
  expect(router.replace).not.toHaveBeenCalled();
});

it("submits the whole query once, including an unblurred limit", () => {
  search = "tab=mine&cursor=abc";
  render(bar());
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "data" } });
  fireEvent.change(screen.getByLabelText("Max minutes"), { target: { value: "۲۵" } });
  fireEvent.submit(screen.getByRole("search"));
  act(() => void vi.advanceTimersByTime(450));
  expect(router.push).toHaveBeenCalledTimes(1);
  expect(router.push).toHaveBeenCalledWith("/en/list?tab=mine&max_minutes=25&q=data", { scroll: false });
  expect(router.replace).not.toHaveBeenCalled();
});

it("clears unsent changes without replacing the current page", () => {
  render(bar());
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "draft" } });
  fireEvent.click(screen.getByRole("button", { name: "Clear all" }));
  act(() => void vi.advanceTimersByTime(450));
  expect(value("Title")).toBe("");
  expect(router.push).not.toHaveBeenCalled();
  expect(router.replace).not.toHaveBeenCalled();
});
