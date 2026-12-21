"use server";

import { refresh } from "next/cache";
import { redirect } from "next/navigation";
import { getLocale, getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { flag, idempotency, settle, text } from "@/lib/actions";
import { calendarAuthorization, calendarReturnTo } from "@/lib/google-calendar";
import { env } from "@/lib/env";
import { zonedToUtcIso } from "@/lib/tz";
import { call } from "@/lib/v";

export async function connectCalendar(form: FormData): Promise<ActionResult> {
  const provider = text(form, "provider") ?? "google";
  const result = await call<{ id: string; authorize_url?: string }>("POST", "/v1/calendars", {
    headers: idempotency(form),
    body: {
      provider,
      scope_level: flag(form, "write") ? "events" : "freebusy",
      write_target: flag(form, "write"),
      return_to: calendarReturnTo(env().APP_URL, await getLocale()),
    },
  });
  const t = await getTranslations("calendars");
  if (result.ok && (result.data?.authorize_url || provider === "google")) {
    const { OIDC_PUBLIC_ISSUER, OIDC_ISSUER } = env();
    const url = calendarAuthorization(result.data?.authorize_url ?? "", OIDC_PUBLIC_ISSUER ?? OIDC_ISSUER);
    if (!url || provider !== "google") {
      return { ok: false, error: { status: 502, title: t("badRedirect") } };
    }
    redirect(url);
  }
  return settle(result, t("connected"));
}

export async function setRole(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("calendars");
  const body: Record<string, boolean | string> = {};
  if (form.has("check_conflicts_set")) body.check_conflicts = flag(form, "check_conflicts");
  if (form.has("write_target_set")) body.write_target = flag(form, "write_target");
  return settle(await call("PATCH", `/v1/calendars/${text(form, "id")}`, { body }), t("saved"));
}

export async function disconnect(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("calendars");
  return settle(await call("DELETE", `/v1/calendars/${text(form, "id")}`), t("disconnected"));
}

export async function resync(form: FormData): Promise<ActionResult<{ status: string }>> {
  const t = await getTranslations("calendars");
  const result = await call<{ status: string; check_result?: string }>(
    "POST",
    `/v1/calendars/${text(form, "id")}/resync`,
  );
  if (result.ok && result.data?.check_result !== "passed" && result.data?.check_result !== "consent") {
    refresh();
    const revoked = result.data?.status === "revoked";
    return { ok: false, error: { status: revoked ? 409 : 503, title: t(revoked ? "revokedHint" : "failedCheck") } };
  }
  return settle(result, result.data?.status === "pending" ? t("pendingHint") : t("synced"));
}

export async function createFeed(form: FormData): Promise<ActionResult<{ url: string; webcal_url: string }>> {
  return settle(
    await call<{ url: string; webcal_url: string }>("POST", "/v1/calendar-feeds", { headers: idempotency(form) }),
  );
}

export async function revokeFeed(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("calendars");
  return settle(await call("DELETE", `/v1/calendar-feeds/${text(form, "id")}`), t("feedRevoked"));
}

export async function addTestEvent(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("calendars");
  const start = text(form, "start");
  const minutes = Number(text(form, "minutes") ?? 60);
  if (!start) return { ok: false, error: { status: 422, title: t("pickTime") } };
  const iso = zonedToUtcIso(start, "Asia/Tehran");
  const end = new Date(new Date(iso).getTime() + minutes * 60000).toISOString();
  return settle(
    await call("POST", `/v1/dev/test-calendar/${text(form, "id")}/events`, {
      body: { start: iso, end, summary: "جلسه‌ی خارج از وقت" },
    }),
    t("eventAdded"),
  );
}
