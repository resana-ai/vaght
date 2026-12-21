"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { idempotency, int, settle, text } from "@/lib/actions";
import { zonedToUtcIso } from "@/lib/tz";
import { call } from "@/lib/v";

const id = (form: FormData) => text(form, "id") ?? "";

export async function cancelBooking(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(
    await call("POST", `/v1/bookings/${id(form)}/cancel`, {
      body: { reason_code: text(form, "reason_code") ?? "other" },
      headers: idempotency(form),
    }),
    t("cancelled"),
  );
}

export async function approveBooking(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(await call("POST", `/v1/bookings/${id(form)}/approve`), t("approvedSaved"));
}

export async function declineBooking(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(await call("POST", `/v1/bookings/${id(form)}/reject`), t("declinedSaved"));
}

export async function rescheduleBooking(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  const start = zonedToUtcIso(text(form, "start") ?? "", text(form, "tz") ?? "Asia/Tehran");
  return settle(
    await call("POST", `/v1/bookings/${id(form)}/reschedule`, {
      body: { start },
      headers: idempotency(form),
    }),
    t("rescheduled"),
  );
}

export async function markNoShow(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(
    await call("POST", `/v1/bookings/${id(form)}/no-show`, {
      body: { party: text(form, "party") ?? "guest" },
    }),
    t("noShowMarked"),
  );
}

export async function undoNoShow(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(await call("DELETE", `/v1/bookings/${id(form)}/no-show`), t("noShowUndone"));
}

export async function attended(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(await call("POST", `/v1/bookings/${id(form)}/attended`), t("attendedSaved"));
}

export async function requestReschedule(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(
    await call("POST", `/v1/bookings/${id(form)}/request-reschedule`, {
      body: {},
    }),
    t("requested"),
  );
}

export async function reassign(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("bookings");
  return settle(
    await call("POST", `/v1/bookings/${id(form)}/reassign`, {
      body: {
        from_host_id: text(form, "from_host_id"),
        to_host_id: text(form, "to_host_id") ?? null,
        expected_version: int(form, "expected_version"),
        coverage_pool_id: text(form, "coverage_pool_id"),
      },
      headers: idempotency(form),
    }),
    t("reassigned"),
  );
}
