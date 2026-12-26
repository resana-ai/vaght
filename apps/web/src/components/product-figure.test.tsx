import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { expect, it, vi } from "vitest";
import { type Destination, destinations, ProductFigure } from "./product-figure";

// The router requires a Next request. Browser tests cover the localized URLs.
vi.mock("@/i18n/navigation", () => ({ Link: "a" }));

const show = (locale: string, links?: Destination[]) =>
  render(
    <NextIntlClientProvider locale={locale} messages={{}} timeZone="Asia/Tehran">
      <ProductFigure panel links={links} />
    </NextIntlClientProvider>,
  );

it.each(Object.keys(destinations) as Destination[])("%s is drawn and has its button", (href) => {
  const { container } = show("fa", [href]);
  expect(container.querySelector(`[data-part="${href}"]`)).not.toBeNull();
  expect(screen.getByRole("button")).toHaveAccessibleName(destinations[href].label[1]);
  expect(screen.getByRole("link")).toHaveAttribute("href", href);
});

it.each(["fa", "en"])("keyboard and pointer select one of the visible text alternatives (%s)", async (locale) => {
  const user = userEvent.setup();
  show(locale);
  const [first, second] = screen.getAllByRole("button");
  const alternatives = screen.getAllByRole("link");
  expect(alternatives).toHaveLength(2);
  expect(alternatives[0]).toHaveAccessibleName(first!.getAttribute("aria-label")!);
  expect(alternatives[1]).toHaveAccessibleName(second!.getAttribute("aria-label")!);
  await user.tab();
  expect(first).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(alternatives[0]!.closest("li")).toHaveAttribute("data-active", "true");
  expect(alternatives[0]).toHaveAttribute("href", "/app/event-types/new");
  await user.hover(second!);
  expect(alternatives[1]!.closest("li")).toHaveAttribute("data-active", "true");
  expect(alternatives[1]).toHaveAttribute("href", "/app/availability");
  await user.click(second!);
  await user.unhover(second!);
  expect(second).toHaveAttribute("aria-pressed", "true");
});
