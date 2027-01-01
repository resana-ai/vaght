import { screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { MESSAGES, renderUI } from "@/test/intl";
import { LinkRow } from "./links";

vi.mock("./actions", () => ({ createLink: vi.fn(), revokeLink: vi.fn(), sendLink: vi.fn() }));

it.each([
  ["en", "Send link (2/3)", "Request accepted"],
  ["fa", "ارسال لینک (۲/۳)", "درخواست ارسال پذیرفته شد"],
] as const)("shows a localized send limit without promising SMS delivery (%s)", (locale, button, receipt) => {
  renderUI(
    <LinkRow
      title="Interview"
      locale={locale}
      link={{
        id: "link",
        event_type_id: "event",
        status: "active",
        expires_at: "2027-03-02T10:00:00Z",
        max_uses: 1,
        uses: 0,
        external_ref: null,
        sent_count: 2,
        url: null,
        holds: [],
      }}
    />,
    locale,
  );
  expect(screen.getByRole("button", { name: button })).toBeEnabled();
  expect(MESSAGES[locale].links.sent).toBe(receipt);
});
