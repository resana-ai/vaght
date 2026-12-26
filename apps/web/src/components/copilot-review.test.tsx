import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { copilotContext, copilotUrl } from "@/lib/copilot";
import { CopilotReview } from "./copilot-review";

afterEach(() => vi.unstubAllEnvs());

it("leaves independent installations and unknown organizations alone", () => {
  for (const config of [
    "",
    "javascript:bad",
    "http://",
    "https://user@core.invalid/copilot",
    "https://c.invalid/copilot?run=1",
  ]) {
    vi.stubEnv("RESANA_COPILOT_URL", config);
    expect(copilotUrl()).toBeNull();
  }
  vi.stubEnv("RESANA_COPILOT_URL", "https://core.invalid/copilot");
  expect(copilotContext("org_other", ["org_active"])).toBeNull();
  expect(copilotContext("org_a&run=1", ["org_a&run=1"])).toBeNull();
  expect(copilotContext(null, [])).toBeNull();
  const { container } = render(<CopilotReview context={null} locale="fa" />);
  expect(container).toBeEmptyDOMElement();
});

it.each(["fa", "en"])("previews ordered, read-only workflows before opening Core (%s)", async (locale) => {
  vi.stubEnv("RESANA_COPILOT_URL", "https://core.invalid/copilot/");
  const context = copilotContext("org_active", ["org_other", { id: "org_active" }]);
  const user = userEvent.setup();
  render(<CopilotReview context={context} locale={locale} />);
  const link = screen.getByRole("link");
  const read = () => new URL(link.getAttribute("href")!);
  expect(read().href).toBe("https://core.invalid/copilot?org=org_active&lang=" + locale + "&playbook=vaght_calendar");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  const chooser = screen.getByRole("combobox");
  await user.selectOptions(chooser, "interview_kit");
  expect(read().searchParams.get("playbook")).toBe("interview_kit");
  expect(screen.getAllByRole("listitem")).toHaveLength(3);
  await user.selectOptions(chooser, "pipeline_insights");
  expect(read().searchParams.get("days")).toBe("30");
  await user.selectOptions(screen.getAllByRole("combobox")[1]!, "90");
  expect(read().searchParams.get("days")).toBe("90");
  await user.selectOptions(chooser, "vaght_calendar");
  expect(read().searchParams.has("days")).toBe(false);
  expect(screen.queryByRole("button")).toBeNull();
});
