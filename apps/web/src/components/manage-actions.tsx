"use client";

import { CalendarClock, Check, Plus, Send, Trash2, X } from "lucide-react";
import { Alert } from "@resana/ui/alert";
import { Button } from "@resana/ui/button";
import { ConfirmDialog } from "@resana/ui/dialog";
import { Field } from "@resana/ui/field";
import { SectionTitle } from "@resana/ui/section-title";
import { NativeSelect } from "@resana/ui/select";
import { DateTimeField } from "@/components/date-time-field";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Link, useRouter } from "@/i18n/navigation";

/** What a guest can still do with their booking from the link in their message. */
export function ManageActions({
  token,
  status,
  canChange,
  canReschedule = true,
  attended,
}: {
  token: string;
  status: string;
  canChange: boolean;
  canReschedule?: boolean;
  attended: boolean;
}) {
  const t = useTranslations("link");
  const router = useRouter();
  const [reason, setReason] = useState("other");
  const [open, setOpen] = useState<"cancel" | "erase" | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "success" | "danger"; text: string } | null>(null);

  const call = async (path: string, method: string, body?: unknown) => {
    setMessage(null);
    setBusy(true);
    try {
      const response = await fetch(`/api/v/bookings/${token}/${path}`, {
        method,
        headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (response.ok) return true;
      const problem: unknown = await response.json();
      const title = problem && typeof problem === "object" && "title" in problem ? problem.title : null;
      setMessage({ tone: "danger", text: typeof title === "string" && title.trim() ? title : t("failed") });
    } catch {
      setMessage({ tone: "danger", text: t("unconfirmedChange") });
    } finally {
      setBusy(false);
    }
    return false;
  };

  const confirmAttendance = async () => {
    if (!(await call("confirm-attendance", "POST"))) return;
    setMessage({ tone: "success", text: t("attendanceThanks") });
    router.refresh();
  };
  const cancel = async () => {
    if (!(await call("cancel", "POST", { reason_code: reason }))) return;
    setOpen(null);
    router.refresh();
  };
  const erase = async () => {
    if (!(await call("guest-data", "DELETE"))) return;
    setOpen(null);
    router.push("/");
  };
  const show = (next: typeof open) => {
    setMessage(null);
    setOpen(next);
  };
  const notice = message ? <Alert tone={message.tone}>{message.text}</Alert> : null;

  return (
    <div className="space-y-3">
      {!open ? notice : null}
      {status === "confirmed" ? (
        <div className="flex flex-wrap gap-2">
          {!attended ? (
            <Button type="button" variant="outline" loading={busy} onClick={() => void confirmAttendance()}>
              <Check aria-hidden /> {t("iWillCome")}
            </Button>
          ) : null}
          {canChange ? (
            <>
              {canReschedule ? (
                <Button asChild variant="outline">
                  <Link href={`/b/${token}/reschedule`} prefetch={false}>
                    <CalendarClock aria-hidden /> {t("reschedule")}
                  </Link>
                </Button>
              ) : null}
              <ConfirmDialog
                open={open === "cancel"}
                onOpenChange={(o) => show(o ? "cancel" : null)}
                trigger={
                  <Button type="button" variant="danger-ghost">
                    <X aria-hidden /> {t("cancel")}
                  </Button>
                }
                title={t("cancelTitle")}
                description={
                  <NativeSelect aria-label={t("reason")} value={reason} onChange={(e) => setReason(e.target.value)}>
                    {(["conflict", "no_longer_needed", "illness", "other"] as const).map((r) => (
                      <option key={r} value={r}>
                        {t(`reasons.${r}`)}
                      </option>
                    ))}
                  </NativeSelect>
                }
                confirmLabel={t("cancelConfirm")}
                cancelLabel={t("keep")}
                tone="danger"
                loading={busy}
                onConfirm={cancel}
              >
                {open === "cancel" ? notice : null}
              </ConfirmDialog>
            </>
          ) : (
            <p className="text-sm text-muted">{t("contactHost")}</p>
          )}
        </div>
      ) : null}
      <ConfirmDialog
        open={open === "erase"}
        onOpenChange={(o) => show(o ? "erase" : null)}
        trigger={
          <Button type="button" variant="link" size="sm">
            <Trash2 aria-hidden /> {t("eraseData")}
          </Button>
        }
        title={t("eraseTitle")}
        description={t("eraseBody")}
        confirmLabel={t("eraseConfirm")}
        cancelLabel={t("keep")}
        tone="danger"
        loading={busy}
        onConfirm={erase}
      >
        {open === "erase" ? notice : null}
      </ConfirmDialog>
    </div>
  );
}

/** "None of these fits": up to three preferred windows for the coordinator. */
export function NoneFits({ token }: { token: string }) {
  const t = useTranslations("link");
  const [windows, setWindows] = useState([{ start: "", end: "" }]);
  const [state, setState] = useState<"idle" | "sent" | "failed">("idle");
  const [busy, setBusy] = useState(false);
  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setState("idle");
    try {
      const body = {
        windows: windows
          .filter((w) => w.start && w.end)
          .map((w) => ({ start: new Date(w.start).toISOString(), end: new Date(w.end).toISOString() })),
      };
      const response = await fetch(`/api/v/links/${token}/preferences`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setState(response.ok ? "sent" : "failed");
    } catch {
      setState("failed");
    } finally {
      setBusy(false);
    }
  };
  if (state === "sent") return <Alert tone="success">{t("noneFitsSent")}</Alert>;
  return (
    <form
      onSubmit={send}
      className="space-y-3 rounded-card border border-line bg-surface p-4"
      aria-label={t("noneFits")}
    >
      <SectionTitle className="text-base font-semibold">{t("noneFits")}</SectionTitle>
      <p className="text-sm text-muted">{t("noneFitsBody")}</p>
      {windows.map((w, i) => (
        <div key={i} className="grid gap-2 sm:grid-cols-2">
          <Field label={t("from")}>
            <DateTimeField
              required
              value={w.start}
              onChange={(start) => setWindows(windows.map((x, j) => (j === i ? { ...x, start } : x)))}
            />
          </Field>
          <Field label={t("to")}>
            <DateTimeField
              required
              value={w.end}
              onChange={(end) => setWindows(windows.map((x, j) => (j === i ? { ...x, end } : x)))}
            />
          </Field>
        </div>
      ))}
      {state === "failed" ? <Alert tone="danger">{t("failed")}</Alert> : null}
      <div className="flex gap-2">
        {windows.length < 3 ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setWindows([...windows, { start: "", end: "" }])}
          >
            <Plus aria-hidden /> {t("addWindow")}
          </Button>
        ) : null}
        <Button type="submit" loading={busy}>
          <Send aria-hidden /> {t("send")}
        </Button>
      </div>
    </form>
  );
}
