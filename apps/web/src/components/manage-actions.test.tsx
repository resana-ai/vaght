import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NoneFits, ManageActions } from "./manage-actions";
import { MESSAGES, renderUI } from "@/test/intl";

const refresh = vi.fn();
const push = vi.fn();
vi.mock("@/i18n/navigation", () => ({ useRouter: () => ({ refresh, push }), Link: "a" }));

const missing: string[] = [];
const fetchMock = vi.fn();

beforeEach(() => {
  refresh.mockReset();
  push.mockReset();
  missing.length = 0;
  fetchMock.mockReset().mockResolvedValue(new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(console, "error").mockImplementation((message: unknown) => {
    if (String(message).includes("MISSING_MESSAGE")) missing.push(String(message));
  });
});
afterEach(() => vi.restoreAllMocks());

describe("what a guest can do with the link in their message", () => {
  it.each(["en", "fa"] as const)(
    "retains the %s reason and allows retry after an unconfirmed cancellation",
    async (locale) => {
      const t = MESSAGES[locale].link;
      fetchMock.mockRejectedValueOnce(new TypeError("offline"));
      renderUI(<ManageActions token="tok" status="confirmed" canChange attended />, locale);
      await userEvent.click(screen.getByRole("button", { name: t.cancel }));
      const dialog = within(await screen.findByRole("alertdialog"));
      await userEvent.selectOptions(dialog.getByRole("combobox"), "conflict");
      await userEvent.click(dialog.getByRole("button", { name: t.cancelConfirm }));
      expect(await dialog.findByRole("alert")).toBeVisible();
      expect(dialog.getByRole("combobox")).toHaveValue("conflict");
      expect(refresh).not.toHaveBeenCalled();
      await userEvent.click(dialog.getByRole("button", { name: t.cancelConfirm }));
      expect(fetchMock.mock.calls).toHaveLength(2);
      expect(JSON.parse(fetchMock.mock.calls[1]![1].body)).toEqual({ reason_code: "conflict" });
      expect(refresh).toHaveBeenCalledOnce();
    },
  );

  it("keeps the erase confirmation and avoids reporting success on an unreadable error", async () => {
    const t = MESSAGES.en.link;
    fetchMock.mockResolvedValueOnce(new Response("busy", { status: 503 }));
    renderUI(<ManageActions token="tok" status="confirmed" canChange attended />, "en");
    await userEvent.click(screen.getByRole("button", { name: t.eraseData }));
    const dialog = within(await screen.findByRole("alertdialog"));
    await userEvent.click(dialog.getByRole("button", { name: t.eraseConfirm }));
    expect(await dialog.findByRole("alert")).toBeVisible();
    expect(push).not.toHaveBeenCalled();
    await userEvent.click(dialog.getByRole("button", { name: t.eraseConfirm }));
    expect(push).toHaveBeenCalledWith("/");
  });

  it("does not refresh on an interrupted attendance confirmation", async () => {
    const t = MESSAGES.en.link;
    fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    renderUI(<ManageActions token="tok" status="confirmed" canChange attended={false} />, "en");
    const button = screen.getByRole("button", { name: t.iWillCome });
    await userEvent.click(button);
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(button).toBeEnabled();
    expect(refresh).not.toHaveBeenCalled();
    await userEvent.click(button);
    expect(await screen.findByText(t.attendanceThanks)).toBeVisible();
    expect(refresh).toHaveBeenCalledOnce();
  });
  it("shows every action in Persian with real messages", () => {
    renderUI(<ManageActions token="tok" status="confirmed" canChange attended={false} />);
    expect(screen.getByRole("button", { name: MESSAGES.fa.link.iWillCome })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: MESSAGES.fa.link.reschedule })).toHaveAttribute(
      "href",
      "/b/tok/reschedule",
    );
    expect(screen.getByRole("button", { name: MESSAGES.fa.link.cancel })).toBeInTheDocument();
    expect(missing).toEqual([]);
  });

  it("says «talk to the host» once the self-service deadline has passed", () => {
    renderUI(<ManageActions token="tok" status="confirmed" canChange={false} attended />, "en");
    expect(screen.getByText(MESSAGES.en.link.contactHost)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: MESSAGES.en.link.cancel })).not.toBeInTheDocument();
    expect(missing).toEqual([]);
  });

  it("confirms attendance with one tap", async () => {
    renderUI(<ManageActions token="tok" status="confirmed" canChange attended={false} />);
    await userEvent.click(screen.getByRole("button", { name: MESSAGES.fa.link.iWillCome }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v/bookings/tok/confirm-attendance",
      expect.objectContaining({ method: "POST" }),
    );
    expect(await screen.findByText(MESSAGES.fa.link.attendanceThanks)).toBeInTheDocument();
    expect(refresh).toHaveBeenCalled();
  });

  it("cancels with a reason after a confirmation", async () => {
    renderUI(<ManageActions token="tok" status="confirmed" canChange attended />, "en");
    await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.link.cancel }));
    await userEvent.click(await screen.findByRole("button", { name: MESSAGES.en.link.cancelConfirm }));
    const [, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ reason_code: "other" });
    expect(missing).toEqual([]);
  });

  it("hides the actions of a booking that is already over but keeps «erase my data»", () => {
    renderUI(<ManageActions token="tok" status="cancelled" canChange attended />);
    expect(screen.queryByRole("button", { name: MESSAGES.fa.link.cancel })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: MESSAGES.fa.link.eraseData })).toBeInTheDocument();
  });
});

describe("«none of these times fits»", () => {
  it.each([false, true])("sends the windows the candidate chose after interruption %s", async (interrupted) => {
    renderUI(<NoneFits token="lnk" />);
    for (const [field, hour] of [
      [MESSAGES.fa.link.from, "10"],
      [MESSAGES.fa.link.to, "12"],
    ] as const) {
      await userEvent.click(screen.getByRole("button", { name: field }));
      await userEvent.click(await screen.findByRole("button", { name: "امروز" }));
      const hours = screen.getAllByRole("combobox", { name: "ساعت" });
      await userEvent.selectOptions(hours[hour === "10" ? 0 : 1] as HTMLElement, hour);
    }
    const send = screen.getByRole("button", { name: MESSAGES.fa.link.send });
    if (interrupted) {
      fetchMock.mockRejectedValueOnce(new TypeError("offline"));
      await userEvent.click(send);
      expect(await screen.findByRole("alert")).toBeVisible();
      expect(send).toBeEnabled();
      expect(fetchMock).toHaveBeenCalledOnce();
    }
    await userEvent.click(send);
    const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit];
    expect(url).toBe("/api/v/links/lnk/preferences");
    if (interrupted) expect(init.body).toEqual(fetchMock.mock.calls[0]![1].body);
    const { windows } = JSON.parse(String(init.body)) as { windows: { start: string; end: string }[] };
    expect(windows).toHaveLength(1);
    expect(Date.parse(windows[0]!.end) - Date.parse(windows[0]!.start)).toBe(2 * 3600_000);
    expect(await screen.findByText(MESSAGES.fa.link.noneFitsSent)).toBeInTheDocument();
  });
});
