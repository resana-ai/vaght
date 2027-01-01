import { ConfirmDialog } from "@resana/ui/dialog";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { renderUI } from "@/test/intl";
import { CommandField, CommandPalette, openCommandMenu } from "./command-palette";

const product = "vaght";

it.each(["en", "fa"] as const)("keeps the %s confirmation in control until Escape", async (locale) => {
  const user = userEvent.setup();
  const commit = vi.fn();
  const cancel = locale === "en" ? "Cancel" : "لغو";
  const title = locale === "en" ? "Archive" : "بایگانی";
  renderUI(
    <>
      <ConfirmDialog
        trigger={<button>{title}</button>}
        title={title}
        description={title}
        cancelLabel={cancel}
        confirmLabel={title}
        onConfirm={commit}
      />
      <CommandPalette locale={locale} product={product} />
    </>,
    locale,
  );
  const button = screen.getByRole("button", { name: title });
  await user.click(button);
  const stay = screen.getByRole("button", { name: cancel });
  await waitFor(() => expect(stay).toHaveFocus());
  const shortcut = { ctrlKey: true, key: locale === "en" ? "k" : "ن", code: "KeyK" };
  fireEvent.keyDown(stay, shortcut);
  expect(screen.queryByRole("combobox", { hidden: true })).toBeNull();
  expect(stay).toHaveFocus();
  act(() => openCommandMenu());
  expect(screen.queryByRole("combobox", { hidden: true })).toBeNull();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(button).toHaveFocus());
  expect(commit).not.toHaveBeenCalled();
  fireEvent.keyDown(button, shortcut);
  expect(screen.getByRole("combobox")).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(button).toHaveFocus();
});

it("drops the old dialog on a route change without reopening it on return", async () => {
  const user = userEvent.setup();
  const draw = (pathname: string) => (
    <>
      <CommandField locale="en" copilot={false} />
      <CommandPalette locale="en" pathname={pathname} product={product} />
    </>
  );
  const { rerender } = render(draw("/list"));
  const button = screen.getByRole("button");
  await user.click(button);
  await user.type(screen.getByRole("combobox"), "Intro");
  rerender(draw("/list"));
  expect(screen.getByRole("combobox")).toHaveValue("Intro");
  rerender(draw("/detail"));
  expect(screen.queryByRole("dialog")).toBeNull();
  rerender(draw("/list"));
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(button);
  expect(screen.getByRole("combobox")).toHaveValue("");
});

it("dismisses a stale filter on history traversal within the page", async () => {
  const user = userEvent.setup();
  render(
    <>
      <CommandField locale="fa" copilot={false} />
      <CommandPalette locale="fa" pathname="/list" product={product} />
    </>,
  );
  const button = screen.getByRole("button");
  await user.click(button);
  await user.type(screen.getByRole("combobox"), "گزارش");
  act(() => {
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(button);
  expect(screen.getByRole("combobox")).toHaveValue("");
  await user.keyboard("{Escape}");
  expect(button).toHaveFocus();
});
