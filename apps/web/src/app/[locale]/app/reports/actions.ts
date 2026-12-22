"use server";

import { getTranslations } from "next-intl/server";
import { redirect } from "next/navigation";
import type { ActionResult } from "@/lib/action-result";
import { idempotency, settle, text } from "@/lib/actions";
import { call } from "@/lib/v";

export async function startExport(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("reports");
  const result = await call<{ url?: string }>("POST", "/v1/exports", {
    body: {
      format: "csv",
      group_by: text(form, "group_by") ?? "",
      cal: text(form, "cal") ?? "",
      from: text(form, "from") ?? "",
      to: text(form, "to") ?? "",
    },
    headers: idempotency(form),
  });
  if (result.ok && result.data?.url) redirect(result.data.url);
  return settle(result, t("exportStarted"));
}
