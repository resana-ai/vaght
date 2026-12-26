import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AppShell, type CopilotEntry } from "../app-shell";
import { UIProvider } from "../provider";

const href = "https://core.example.test/copilot?lang=fa&playbook=review";
function view(locale: "en" | "fa", copilot?: CopilotEntry) {
  render(
    <UIProvider locale={locale}>
      <AppShell brand="Example" navLabel="Sections" pathname="/" nav={[]} copilot={copilot}>
        <h1>Review</h1>
      </AppShell>
    </UIProvider>,
  );
  return within(screen.getByRole("banner"));
}
describe("Header assistant", () => {
  it.each(["en", "fa"] as const)("hands drawer focus to the persistent launcher once in %s", async (locale) => {
    const open = vi.fn(() => document.activeElement);
    const header = view(locale, { href, label: "Resana", onOpen: open });
    const launcher = header.getByRole("link", { name: locale === "fa" ? "دستیار هوشمند" : "AI assistant" });
    const toggle = header.getAllByRole("button").find((button) => button.getAttribute("aria-haspopup") === "dialog")!;
    const user = userEvent.setup();
    await user.click(toggle);
    const drawer = await screen.findByRole("dialog");
    const link = within(drawer).getByRole("link", { name: "Resana" });
    expect(link).toHaveAttribute("href", href);
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    for (const modifier of ["shiftKey", "ctrlKey", "metaKey", "altKey"]) {
      expect(fireEvent.click(link, { [modifier]: true })).toBe(true);
      expect(drawer).toBeInTheDocument();
    }
    expect(open).not.toHaveBeenCalled();
    link.focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    expect(open.mock.results[0]?.value).toBe(launcher);
    expect(launcher).toHaveFocus();
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(toggle);
    await screen.findByRole("dialog");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(toggle).toHaveFocus());
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("keeps the header empty of assistant actions without the caller's context", () => {
    expect(view("fa").queryByRole("link")).toBeNull();
  });
  it("links to the supplied route without copying private page fields", () => {
    const link = view("fa", { href, label: "رسانا" }).getByRole("link", { name: "دستیار هوشمند" });
    expect(link).toHaveAttribute("href", href);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });
  it("supports Enter and primary click without intercepting a modified click", async () => {
    const open = vi.fn();
    const user = userEvent.setup();
    const link = view("en", { href, label: "Resana", onOpen: open }).getByRole("link", { name: "AI assistant" });
    expect(open).not.toHaveBeenCalled();
    link.focus();
    await user.keyboard("{Enter}");
    expect(open).toHaveBeenCalledTimes(1);
    await user.click(link);
    expect(open).toHaveBeenCalledTimes(2);
    for (const modifier of ["shiftKey", "ctrlKey", "metaKey", "altKey"]) {
      expect(fireEvent.click(link, { [modifier]: true })).toBe(true);
    }
    expect(open).toHaveBeenCalledTimes(2);
  });
});
