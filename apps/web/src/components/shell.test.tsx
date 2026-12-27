import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Shell } from "./shell";
import { MESSAGES, renderUI } from "@/test/intl";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={typeof href === "string" ? href : "/"} {...props}>
      {children}
    </a>
  ),
  usePathname: () => "/app/bookings",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/app/bookings",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

describe("the host console", () => {
  it("shows the host's pages and marks the one they are on", () => {
    renderUI(
      <Shell brand={<span>وقت</span>} userName="نگار احمدی">
        <p>محتوا</p>
      </Shell>,
    );
    const nav = screen.getAllByRole("navigation")[0] as HTMLElement;
    expect(within(nav).getByRole("link", { name: MESSAGES.fa.shell.bookings })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: MESSAGES.fa.shell.availability })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: MESSAGES.fa.shell.pools })).not.toBeInTheDocument(); // team pages are for coordinators
    expect(screen.getByText("محتوا")).toBeInTheDocument();
  });

  it("adds the team pages for a coordinator", () => {
    renderUI(
      <Shell
        brand={<span>Vaght</span>}
        userName="Negar"
        canCoordinate
        copilot={{ url: "http://core/copilot", org: "org_test" }}
      >
        <p>content</p>
      </Shell>,
      "en",
    );
    const nav = screen.getAllByRole("navigation")[0] as HTMLElement;
    expect(within(nav).getByRole("link", { name: MESSAGES.en.shell.pools })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: MESSAGES.en.shell.members })).toBeInTheDocument();
  });
});
