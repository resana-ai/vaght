import { act, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ActionButton, ActionForm, SubmitButton, useDebounced, useFieldError } from "./action-form";
import type { ActionResult } from "@/lib/action-result";
import { renderUI } from "@/test/intl";

const toast = vi.fn();
vi.mock("@resana/ui/toast", () => ({ toast: (...args: unknown[]) => toast(...args), Toaster: () => null }));

function Field({ name }: { name: string }) {
  const error = useFieldError(name);
  return (
    <label>
      {name}
      <input name={name} aria-invalid={Boolean(error)} />
      {error ? <span role="note">{error}</span> : null}
    </label>
  );
}

beforeEach(() => toast.mockClear());

describe("a form that posts to a server action", () => {
  it("sends the fields with an idempotency key and toasts the success", async () => {
    const action = vi.fn(async (): Promise<ActionResult> => ({ ok: true, message: "ذخیره شد" }));
    renderUI(
      <ActionForm action={action} aria-label="f">
        <Field name="title" />
        <SubmitButton>ذخیره</SubmitButton>
      </ActionForm>,
    );
    await userEvent.type(screen.getByLabelText("title"), "مشاوره");
    await userEvent.click(screen.getByRole("button", { name: "ذخیره" }));
    await waitFor(() => expect(action).toHaveBeenCalled());
    const form = (action.mock.calls[0] as unknown as [FormData])[0];
    expect(form.get("title")).toBe("مشاوره");
    expect(String(form.get("_idem"))).toMatch(/[0-9a-f-]{36}/);
    expect(toast).toHaveBeenCalledWith({ title: "ذخیره شد", tone: "success" });
  });

  it("shows the API's message beside the field it rejected", async () => {
    const action = async (): Promise<ActionResult> => ({
      ok: false,
      error: { status: 422, title: "اطلاعات معتبر نیست", fields: { slug: "قبلاً گرفته شده" } },
    });
    renderUI(
      <ActionForm action={action}>
        <Field name="slug" />
        <SubmitButton>ذخیره</SubmitButton>
      </ActionForm>,
    );
    await userEvent.click(screen.getByRole("button", { name: "ذخیره" }));
    expect(await screen.findByRole("note")).toHaveTextContent("قبلاً گرفته شده");
    expect(screen.getByRole("textbox")).toHaveAttribute("aria-invalid", "true");
    expect(toast).not.toHaveBeenCalled(); // field errors are shown in place
  });

  it("toasts a problem that belongs to no field", async () => {
    const action = async (): Promise<ActionResult> => ({
      ok: false,
      error: { status: 409, title: "نسخه‌ی قدیمی", detail: "دوباره باز کنید" },
    });
    renderUI(
      <ActionForm action={action}>
        <SubmitButton>ذخیره</SubmitButton>
      </ActionForm>,
    );
    await userEvent.click(screen.getByRole("button", { name: "ذخیره" }));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith({ title: "نسخه‌ی قدیمی", description: "دوباره باز کنید", tone: "danger" }),
    );
  });

  it("keeps the query visible when showing an answer for a chosen option", async () => {
    const onSuccess = vi.fn();
    renderUI(
      <ActionForm action={async () => ({ ok: true })} reset={false} onSuccess={onSuccess}>
        <select name="event" aria-label="Event" defaultValue="intro">
          <option value="intro">Introduction</option>
          <option value="panel">Interview panel</option>
        </select>
        <SubmitButton>Check</SubmitButton>
      </ActionForm>,
    );
    const input = screen.getByRole("combobox");
    await userEvent.selectOptions(input, "panel");
    await userEvent.click(screen.getByRole("button"));
    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button")).toBeEnabled());
    expect(input).toHaveValue("panel");
  });

  it("clears its inputs after success when asked, and tells the caller", async () => {
    const onSuccess = vi.fn();
    renderUI(
      <ActionForm action={async () => ({ ok: true })} reset onSuccess={onSuccess}>
        <Field name="note" />
        <SubmitButton>افزودن</SubmitButton>
      </ActionForm>,
    );
    await userEvent.type(screen.getByLabelText("note"), "x");
    await userEvent.click(screen.getByRole("button", { name: "افزودن" }));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    expect(screen.getByLabelText("note")).toHaveValue("");
  });

  it("keeps what the person typed when it is refused, and clears it after success", async () => {
    const action = vi
      .fn<(form: FormData) => Promise<ActionResult>>()
      .mockResolvedValueOnce({ ok: false, error: { status: 503, title: "در دسترس نیست" } })
      .mockResolvedValue({ ok: true });
    renderUI(
      <ActionForm action={action}>
        <input aria-label="note" name="note" />
        <SubmitButton>ارسال</SubmitButton>
      </ActionForm>,
    );
    const note = screen.getByLabelText("note");
    await userEvent.type(note, "a long answer");
    await userEvent.click(screen.getByRole("button"));
    await waitFor(() => expect(toast).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByRole("button")).toBeEnabled());
    expect(note).toHaveValue("a long answer");
    await userEvent.click(screen.getByRole("button"));
    await waitFor(() => expect(note).toHaveValue(""));
    expect(action).toHaveBeenCalledTimes(2);
    const keys = action.mock.calls.map(([form]) => form.get("_idem"));
    expect(keys[1]).toBe(keys[0]); // the same try, not a second one
  });
});

describe("a one-click action", () => {
  it("runs at once without a confirmation", async () => {
    const action = vi.fn(async (): Promise<ActionResult> => ({ ok: true }));
    renderUI(
      <ActionButton action={action} fields={{ id: "bkg_1" }} success="انجام شد">
        تأیید
      </ActionButton>,
    );
    await userEvent.click(screen.getByRole("button", { name: "تأیید" }));
    await waitFor(() => expect(action).toHaveBeenCalled());
    expect((action.mock.calls[0] as unknown as [FormData])[0].get("id")).toBe("bkg_1");
    expect(toast).toHaveBeenCalledWith({ title: "انجام شد", tone: "success" });
  });

  it("asks first when it is destructive", async () => {
    const action = vi.fn(async (): Promise<ActionResult> => ({ ok: true }));
    renderUI(
      <ActionButton
        action={action}
        variant="danger"
        confirm={{ title: "لغو رزرو؟", label: "بله، لغو شود", tone: "danger" }}
      >
        لغو
      </ActionButton>,
    );
    await userEvent.click(screen.getByRole("button", { name: "لغو" }));
    expect(action).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: "بله، لغو شود" }));
    await waitFor(() => expect(action).toHaveBeenCalled());
  });
});

describe("typing", () => {
  it("settles after the person stops", async () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(({ value }) => useDebounced(value, 300), { initialProps: { value: "a" } });
    rerender({ value: "ab" });
    expect(result.current).toBe("a");
    await act(async () => {
      vi.advanceTimersByTime(300);
    });
    expect(result.current).toBe("ab");
    vi.useRealTimers();
  });
});
