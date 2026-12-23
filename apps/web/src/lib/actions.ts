import "server-only";
import { refresh } from "next/cache";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import type { ActionResult } from "./action-result";
import type { Result } from "./v";

export { flag, int, list, text } from "./form";

/**
 * Turn an API answer into an {@link ActionResult}: success refreshes the page's server data, a
 * problem keeps its localised title and per-field messages for the form.
 */
export async function settle<T>(result: Result<T>, message?: string): Promise<ActionResult<T>> {
  if (result.status === 401) redirect("/api/auth/refresh");
  if (result.ok) {
    refresh();
    return { ok: true, data: result.data, message };
  }
  const t = await getTranslations("errors");
  const problem = result.problem;
  const fields: Record<string, string> = {};
  for (const issue of problem?.errors ?? []) {
    const name = issue.loc?.at(-1);
    if (name !== undefined && issue.msg) fields[String(name)] = issue.msg;
  }
  return {
    ok: false,
    error: {
      status: result.status,
      title: problem?.title ?? t("genericTitle"),
      detail: problem?.detail,
      code: problem?.code,
      fields: Object.keys(fields).length ? fields : undefined,
    },
  };
}

/** A fresh Idempotency-Key, unless the form sent the one it rendered with (double-submit safe). */
export function idempotency(form?: FormData): { "Idempotency-Key": string } {
  const sent = form?.get("_idem");
  return { "Idempotency-Key": typeof sent === "string" && sent ? sent : crypto.randomUUID() };
}
