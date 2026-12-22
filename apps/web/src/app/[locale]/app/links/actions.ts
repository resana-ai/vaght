"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { idempotency, int, settle, text } from "@/lib/actions";
import { call } from "@/lib/v";

export async function createLink(
  form: FormData,
): Promise<ActionResult<{ id: string; url: string; holds: { start: string }[] }>> {
  const t = await getTranslations("links");
  const prefill: Record<string, string> = {};
  for (const key of ["name", "phone", "email"]) {
    const v = text(form, `prefill_${key}`);
    if (v) prefill[key] = v;
  }
  const holds = int(form, "holds") ?? 0;
  return settle(
    await call<{ id: string; url: string; holds: { start: string }[] }>("POST", "/v1/scheduling-links", {
      headers: idempotency(form),
      body: {
        event_type_id: text(form, "event_type_id"),
        prefill,
        holds: { count: holds, ttl_hours: int(form, "ttl_hours") ?? 24 },
        expires_in_days: int(form, "expires_in_days") ?? 7,
        external_ref: text(form, "external_ref") ?? null,
      },
    }),
    t("created"),
  );
}

export async function sendLink(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("links");
  return settle(
    await call("POST", `/v1/scheduling-links/${text(form, "id")}/send`, {
      body: { locale: text(form, "locale") ?? "fa" },
    }),
    t("sent"),
  );
}

export async function revokeLink(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("links");
  return settle(await call("POST", `/v1/scheduling-links/${text(form, "id")}/revoke`), t("revoked"));
}
