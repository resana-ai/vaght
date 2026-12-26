import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CommandField, CommandPalette, openCommandMenu } from "./command-palette";

const links = [
  { href: "/app/bookings", label: "رزروها" },
  { href: "/app/event-types", label: "انواع جلسه" },
  { href: "/app/availability", label: "ساعت‌های کاری" },
];

afterEach(() => vi.restoreAllMocks());

describe("the command menu (Ctrl+K)", () => {
  it("opens on the shortcut, filters pages by what is typed and jumps", async () => {
    const onNavigate = vi.fn();
    render(<CommandPalette url={null} product="vaght" locale="fa" links={links} onNavigate={onNavigate} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.keyboard("{Control>}k{/Control}");
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("combobox"), "رزرو");
    const option = await screen.findByRole("option", { name: /رزروها/ });
    expect(screen.queryByRole("option", { name: /انواع جلسه/ })).not.toBeInTheDocument();
    await userEvent.click(option);
    expect(onNavigate).toHaveBeenCalledWith("/app/bookings");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("moves with the arrow keys, chooses with Enter and closes with Escape", async () => {
    const onNavigate = vi.fn();
    render(
      <CommandPalette
        url={null}
        product="vaght"
        locale="en"
        links={[
          { href: "/a", label: "Alpha" },
          { href: "/b", label: "Beta" },
        ]}
        onNavigate={onNavigate}
      />,
    );
    act(() => openCommandMenu());
    await screen.findByRole("dialog");
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(onNavigate).toHaveBeenCalledWith("/b");
    act(() => openCommandMenu());
    await screen.findByRole("dialog");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps typed private details local and opens only a named playbook with the active org", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    render(
      <CommandPalette url="https://core.example/copilot" org="org_test" product="vaght" locale="en" links={links} />,
    );
    act(() => openCommandMenu());
    const input = await screen.findByRole("combobox");
    await userEvent.type(input, "guest@example.test{Enter}");
    expect(open).not.toHaveBeenCalled();
    await userEvent.clear(input);
    await userEvent.type(input, "my hosted{Enter}");
    expect(open).toHaveBeenCalledWith(
      "https://core.example/copilot?org=org_test&lang=en&playbook=vaght_calendar",
      "_blank",
      "noopener,noreferrer",
    );
  });

  it("the top-bar field opens the menu, as an icon on a phone", async () => {
    render(
      <>
        <CommandField locale="fa" copilot product="vaght" />
        <CommandField locale="en" copilot={false} compact />
        <CommandPalette url={null} product="vaght" locale="fa" links={links} />
      </>,
    );
    await userEvent.click(screen.getAllByRole("button")[0] as HTMLElement);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });
});
