import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { text } from "@/lib/form";
import { zonedToUtcIso } from "@/lib/tz";

export async function hostStart(
  form: FormData,
): Promise<{ ok: true; start: string } | Extract<ActionResult, { ok: false }>> {
  const local = text(form, "start") ?? "";
  const tz = text(form, "tz") ?? "Asia/Tehran";
  try {
    return { ok: true, start: zonedToUtcIso(local, tz) };
  } catch (error) {
    if (!(error instanceof RangeError)) throw error;
    const t = await getTranslations("errors");
    const title = t("invalidLocalTime");
    return { ok: false, error: { status: 422, title, fields: { start: title } } };
  }
}
