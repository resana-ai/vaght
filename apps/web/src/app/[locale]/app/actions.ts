"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { idempotency, settle, text } from "@/lib/actions";
import { call } from "@/lib/v";

export async function resolveNotice(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("today");
  return settle(
    await call("POST", `/v1/host/notices/${text(form, "id")}/resolve`, { headers: idempotency(form) }),
    t("dismissed"),
  );
}
