import { expect, it } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderUI } from "@/test/intl";
import { MeetingPlanner, calendarEntry } from "./workbench";
it("exports a timed meeting and recovers when the time is cleared", () => {
  const text = calendarEntry(new Date("2026-01-01T12:45:00Z"), 45);
  expect(text).toContain("DTEND:20260101T133000Z");
  renderUI(
    <MeetingPlanner issuedAt="2026-03-19T12:00:00.000Z" fa={false} year={1405} closed={["2026-03-21"]} published />,
    "en",
  );
  expect(screen.getByText(/Listed closure/)).toBeTruthy();
  expect(screen.getByRole("link").getAttribute("href")).toContain("20260321T063000Z");
  const hour = screen.getByLabelText(/Tehran time/, { selector: "#planner-time" });
  fireEvent.change(hour, { target: { value: "11" } });
  expect(screen.getByRole("link").getAttribute("href")).toContain("20260321T073000Z");
  fireEvent.change(hour, { target: { value: "" } });
  expect(screen.queryByRole("link")).toBeNull();
});
