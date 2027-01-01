import { CheckboxField } from "@resana/ui/checkbox";
import { toast } from "@resana/ui/toast";
import { act, fireEvent, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type { ActionResult } from "@/lib/action-result";
import { renderUI } from "@/test/intl";
import { ActionButton, ActionForm, SubmitButton, useFieldError } from "./action-form";

vi.mock("@resana/ui/toast", async (load) => ({ ...(await load<object>()), toast: vi.fn() }));

beforeEach(() => {
  vi.mocked(toast).mockClear();
});

it("keeps the next closure while the submitted one saves, then clears it once", async () => {
  const submitted: FormData[] = [];
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const action = async (data: FormData) => {
    submitted.push(data);
    if (submitted.length === 1) await pending;
    return { ok: true as const };
  };
  renderUI(
    <ActionForm action={action} reset aria-label="Entry">
      <input aria-label="Draft" name="title_fa" />
      <SubmitButton>Save</SubmitButton>
    </ActionForm>,
  );
  const control = screen.getByLabelText("Draft");
  const button = screen.getByRole("button", { name: "Save" });
  const resets = vi.fn();
  screen.getByRole("form", { name: "Entry" }).addEventListener("reset", resets);
  const first = "تعطیلی صبح";
  const next = "تعطیلی عصر";
  fireEvent.change(control, { target: { value: first } });
  await act(async () => fireEvent.click(button));
  expect(submitted[0]?.get("title_fa")).toBe(first);
  expect(button).toBeDisabled();
  control.focus();
  fireEvent.change(control, { target: { value: next } });
  await act(async () => finish());
  expect(control).toHaveValue(next);
  expect(control).toHaveFocus();
  expect(resets).not.toHaveBeenCalled();
  await act(async () => fireEvent.click(button));
  expect(submitted.map((data) => data.get("title_fa"))).toEqual([first, next]);
  expect(submitted[1]?.get("_idem")).not.toBe(submitted[0]?.get("_idem"));
  expect(resets).toHaveBeenCalledTimes(1);
  expect(control).toHaveValue("");
});

function Entry() {
  const error = useFieldError("title");
  return <input name="title" aria-label="Title" aria-invalid={!!error} />;
}

it("reports a refusal inline, retaining text, the checkbox and the same attempt for retry", async () => {
  const action = vi
    .fn<(data: FormData) => Promise<ActionResult>>()
    .mockResolvedValueOnce({ ok: false, error: { title: "Check title", status: 422, fields: { title: "Required" } } })
    .mockResolvedValueOnce({ ok: true });
  renderUI(
    <ActionForm action={action} reset>
      <Entry />
      <CheckboxField name="extra" label="Include extra details" value="include" />
      <SubmitButton>Save</SubmitButton>
    </ActionForm>,
  );
  const field = screen.getByLabelText("Title");
  const option = screen.getByRole("checkbox");
  const button = screen.getByRole("button", { name: "Save" });
  fireEvent.change(field, { target: { value: "My draft" } });
  fireEvent.click(option);
  await act(async () => fireEvent.click(button));
  expect(screen.getByText("Check title")).toBeVisible();
  expect(toast).not.toHaveBeenCalled();
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(field).toHaveValue("My draft");
  expect(option).toBeChecked();
  await act(async () => fireEvent.click(button));
  const [first, second] = action.mock.calls;
  expect(second?.[0].get("extra")).toBe("include");
  expect(second?.[0].get("_idem")).toBe(first?.[0].get("_idem"));
  expect(screen.queryByText("Check title")).toBeNull();
  expect(field).toHaveValue("");
  expect(option).not.toBeChecked();
});

it("announces a standalone action's validation error and rotates its key only on success", async () => {
  const action = vi
    .fn<(data: FormData) => Promise<ActionResult>>()
    .mockResolvedValueOnce({ ok: false, error: { status: 422, title: "Check item", fields: { id: "Invalid" } } })
    .mockResolvedValue({ ok: true });
  renderUI(
    <ActionButton action={action} fields={{ id: "item" }} success="Done">
      Save
    </ActionButton>,
  );
  const button = screen.getByRole("button", { name: "Save" });
  await act(async () => fireEvent.click(button));
  expect(toast).toHaveBeenCalledOnce();
  expect(toast).toHaveBeenCalledWith(expect.objectContaining({ tone: "danger", title: "Check item" }));
  await act(async () => fireEvent.click(button));
  expect(toast).toHaveBeenLastCalledWith({ title: "Done", tone: "success" });
  await act(async () => fireEvent.click(button));
  const keys = action.mock.calls.map(([data]) => data.get("_idem"));
  expect(keys).toHaveLength(3);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[1]);
});
