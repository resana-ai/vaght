"use client";

import { Card } from "@resana/ui/card";
import { Field } from "@resana/ui/field";
import { SectionTitle } from "@resana/ui/section-title";
import { NativeSelect } from "@resana/ui/select";
import { Check, X } from "lucide-react";
import { useNow, useTranslations } from "next-intl";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { DateTimeField } from "@/components/date-time-field";
import { bookingWindow } from "@/lib/booking-window";
import type { Booking } from "@/lib/types";
import {
  approveBooking,
  attended,
  cancelBooking,
  declineBooking,
  markNoShow,
  reassign,
  requestReschedule,
  rescheduleBooking,
  undoNoShow,
} from "../actions";

export function BookingActions({ booking, tz, team }: { booking: Booking; tz: string; team: boolean }) {
  const t = useTranslations("bookings");
  const window = bookingWindow(booking, useNow({ updateInterval: 15_000 }).getTime());
  const active = window.upcoming;
  const waiting = booking.status === "pending_approval";
  return (
    <aside className="space-y-4" aria-label={t("actions")}>
      {window.expired ? (
        <p role="status" className="text-sm text-muted">
          {t("approvalExpired")}
        </p>
      ) : waiting ? (
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold">{t("answerTitle")}</SectionTitle>
          <p className="text-sm text-muted">{t("answerBody")}</p>
          <div className="flex flex-wrap gap-2">
            <ActionButton action={approveBooking} fields={{ id: booking.id }}>
              <Check aria-hidden /> {t("approve")}
            </ActionButton>
            <ActionButton
              variant="danger-ghost"
              action={declineBooking}
              fields={{ id: booking.id }}
              confirm={{ title: t("declineTitle"), description: t("declineBody"), label: t("decline"), tone: "danger" }}
            >
              <X aria-hidden /> {t("decline")}
            </ActionButton>
          </div>
        </Card>
      ) : null}
      {active ? (
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold">{t("move")}</SectionTitle>
          <ActionForm action={rescheduleBooking}>
            <input type="hidden" name="id" value={booking.id} />
            <input type="hidden" name="tz" value={tz} />
            <Field label={t("newTime")} hint={tz}>
              <DateTimeField name="start" required />
            </Field>
            <SubmitButton className="mt-3" variant="outline">
              {t("moveButton")}
            </SubmitButton>
          </ActionForm>
          <ActionButton variant="ghost" action={requestReschedule} fields={{ id: booking.id }}>
            {t("askGuest")}
          </ActionButton>
          {team ? (
            <ActionForm action={reassign}>
              <input type="hidden" name="id" value={booking.id} />
              <Field label={t("reassignFrom")}>
                <NativeSelect name="from_host_id">
                  {booking.hosts.map((h) => (
                    <option key={h.id} value={h.id}>
                      {h.display_name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <SubmitButton className="mt-3" size="sm" variant="outline">
                {t("reassign")}
              </SubmitButton>
            </ActionForm>
          ) : null}
        </Card>
      ) : null}
      {window.noShow || window.attendance || window.undo ? (
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold">{t("attendance")}</SectionTitle>
          {window.undo ? (
            <ActionButton variant="outline" action={undoNoShow} fields={{ id: booking.id }}>
              {t("undoNoShow")}
            </ActionButton>
          ) : (
            <div className="flex flex-wrap gap-2">
              {window.attendance ? (
                <ActionButton variant="outline" action={attended} fields={{ id: booking.id }}>
                  {t("came")}
                </ActionButton>
              ) : null}
              {window.noShow ? (
                <ActionButton
                  variant="danger-ghost"
                  action={markNoShow}
                  fields={{ id: booking.id, party: "guest" }}
                  confirm={{
                    title: t("noShowTitle"),
                    description: t("noShowBody"),
                    label: t("noShowGuest"),
                    tone: "danger",
                  }}
                >
                  {t("noShowGuest")}
                </ActionButton>
              ) : null}
            </div>
          )}
        </Card>
      ) : null}
      {active && !waiting ? (
        <Card className="space-y-3 p-5">
          <SectionTitle className="font-semibold text-danger-fg">{t("cancelTitle")}</SectionTitle>
          <ActionForm action={cancelBooking}>
            <input type="hidden" name="id" value={booking.id} />
            <Field label={t("reason")}>
              <NativeSelect name="reason_code" defaultValue="other">
                {(["conflict", "no_longer_needed", "illness", "other"] as const).map((r) => (
                  <option key={r} value={r}>
                    {t(`reasons.${r}`)}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <SubmitButton className="mt-3" variant="danger">
              {t("cancel")}
            </SubmitButton>
          </ActionForm>
        </Card>
      ) : null}
    </aside>
  );
}
