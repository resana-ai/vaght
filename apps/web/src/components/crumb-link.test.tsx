import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { expect, it } from "vitest";
import { PageHeader } from "@resana/ui/page-header";
import { crumbLink } from "./app-link";

const paths = ["/app/event-types", "/app/bookings"];

it.each(["en", "fa"])("keeps %s when following a breadcrumb to a list or parent record", async (locale) => {
  const user = userEvent.setup();
  const name = locale === "en" ? "Details" : "جزئیات";
  const pathsToParents = paths.map((href, index) => ({ label: String(index + 1), href }));
  render(
    <NextIntlClientProvider locale={locale} messages={{}} timeZone="Asia/Tehran">
      <PageHeader
        title={name}
        device={false}
        renderLink={crumbLink}
        breadcrumbs={[...pathsToParents, { label: name }]}
      />
    </NextIntlClientProvider>,
  );
  const trail = within(screen.getByRole("navigation"));
  expect(trail.getByText(name)).toHaveAttribute("aria-current", "page");
  const links = trail.getAllByRole("link");
  expect(links).toHaveLength(paths.length);
  for (const [i, path] of paths.entries()) {
    await user.tab();
    expect(links[i]).toHaveFocus();
    expect(links[i]).toHaveAttribute("href", (locale === "en" ? "/en" : "") + path);
  }
});
