import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CommandPalette } from "@/components/command-palette";

afterEach(cleanup);

it("leaves Enter and Escape to the IME before committing a destination", () => {
  const go = vi.fn();
  const ask = vi.fn();
  window.addEventListener("resana:copilot-ask", ask);
  try {
    render(
      <CommandPalette product="vaght" locale="fa" onNavigate={go} links={[{ href: "/reviews", label: "بررسی" }]} />,
    );
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "بررسی" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    fireEvent.keyDown(input, { key: "Escape", isComposing: true });
    expect(ask).not.toHaveBeenCalled();
    expect(go).not.toHaveBeenCalled();
    expect(screen.getByRole("combobox")).toBe(input);
    fireEvent.keyDown(input, { key: "Enter" });
    expect(go).toHaveBeenCalledWith("/reviews");
    expect(screen.queryByRole("dialog")).toBeNull();
  } finally {
    window.removeEventListener("resana:copilot-ask", ask);
  }
});
