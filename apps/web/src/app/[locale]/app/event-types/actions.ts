"use server";

import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { idempotency, int, settle, text } from "@/lib/actions";
import { call, ifMatch } from "@/lib/v";
import { eventTypeBody as body } from "./event-type-body";

export async function createEventType(form: FormData): Promise<ActionResult> {
  const result = await call<{ id: string }>("POST", "/v1/event-types", {
    body: body(form),
    headers: idempotency(form),
  });
  if (result.ok) redirect(`/app/event-types/${result.data?.id}`);
  return settle(result);
}

export async function updateEventType(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("eventTypes");
  const id = text(form, "id");
  return settle(
    await call("PATCH", `/v1/event-types/${id}`, {
      body: body(form),
      headers: ifMatch(int(form, "version") ?? 1),
    }),
    t("saved"),
  );
}

export async function duplicateEventType(form: FormData): Promise<ActionResult> {
  const result = await call<{ id: string }>("POST", `/v1/event-types/${text(form, "id")}/duplicate`);
  if (result.ok) redirect(`/app/event-types/${result.data?.id}`);
  return settle(result);
}

export async function setStatus(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("eventTypes");
  return settle(
    await call("PATCH", `/v1/event-types/${text(form, "id")}`, {
      body: { status: text(form, "status") },
      headers: ifMatch(int(form, "version") ?? 1),
    }),
    t("saved"),
  );
}
