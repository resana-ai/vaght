import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { renderUI } from "@/test/intl";
import { Explain } from "./editors";

const explain = vi.hoisted(() => vi.fn());
vi.mock("./actions", () => ({ explain }));
vi.mock("@resana/ui/date-picker", () => ({
  DatePicker: ({ value, onChange }: { value: string | null; onChange: (date: string) => void }) => (
    <input aria-label="Day" value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
  ),
}));

const offered = { ok: true, data: { offered: true, reasons: [] } };
const message = "Guests see this time.";

function openCheck() {
  explain.mockReset();
  const eventTypes = [
    { id: "intro", title: "Introduction" },
    { id: "panel", title: "Interview panel" },
  ];
  renderUI(<Explain eventTypes={eventTypes} tz="Europe/Berlin" />, "en");
  fireEvent.change(screen.getByLabelText("Day"), { target: { value: "2027-03-28" } });
  return {
    type: screen.getByRole("combobox", { name: "Event type" }),
    submit: screen.getByRole("button", { name: "Check" }),
  };
}

it("keeps the checked event selected and clears its answer when the host changes the request", async () => {
  const { type, submit } = openCheck();
  explain.mockResolvedValue(offered);
  await userEvent.selectOptions(type, "panel");
  await userEvent.click(submit);
  expect(await screen.findByText(message)).toBeInTheDocument();
  const [sent] = explain.mock.calls[0] as [FormData];
  expect(sent.get("event_type_id")).toBe("panel");
  expect(type).toHaveValue("panel");
  await userEvent.selectOptions(type, "intro");
  expect(screen.queryByText(message)).not.toBeInTheDocument();
  await userEvent.click(submit);
  expect(await screen.findByText(message)).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Minute" }), "15");
  expect(screen.queryByText(message)).not.toBeInTheDocument();
});

it("does not show a late answer beside a different date", async () => {
  const { submit } = openCheck();
  const pending = Promise.withResolvers<typeof offered>();
  explain.mockReturnValueOnce(pending.promise);
  await userEvent.click(submit);
  await waitFor(() => expect(explain).toHaveBeenCalledTimes(1));
  fireEvent.change(screen.getByLabelText("Day"), { target: { value: "2027-03-29" } });
  await act(async () => pending.resolve(offered));
  await waitFor(() => expect(submit).toBeEnabled());
  expect(screen.getByLabelText("Day")).toHaveValue("2027-03-29");
  expect(screen.queryByText(message)).not.toBeInTheDocument();
});
