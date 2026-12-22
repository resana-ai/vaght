"use server";

import { getTranslations } from "next-intl/server";
import type { ActionResult } from "@/lib/action-result";
import { flag, idempotency, int, list, settle, text } from "@/lib/actions";
import { call, ifMatch } from "@/lib/v";
import { zonedToUtcIso } from "@/lib/tz";

export async function createPool(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(
    await call("POST", "/v1/pools", {
      body: { name: text(form, "name"), strategy: text(form, "strategy") ?? "balanced" },
      headers: idempotency(form),
    }),
    t("poolCreated"),
  );
}

export async function updatePool(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(
    await call("PATCH", `/v1/pools/${text(form, "id")}`, {
      body: { name: text(form, "name"), strategy: text(form, "strategy") },
      headers: ifMatch(int(form, "version") ?? 1),
    }),
    t("saved"),
  );
}

export async function addMember(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(
    await call("POST", `/v1/pools/${text(form, "pool_id")}/members`, {
      body: {
        host_id: text(form, "host_id"),
        weight: int(form, "weight") ?? 1,
        priority: int(form, "priority") ?? 3,
        daily_cap: int(form, "daily_cap") ?? null,
        weekly_cap: int(form, "weekly_cap") ?? null,
        approve_no_busy: flag(form, "approve_no_busy"),
      },
    }),
    t("memberAdded"),
  );
}

export async function updateMember(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  const paused = text(form, "paused_until");
  return settle(
    await call("PATCH", `/v1/pools/${text(form, "pool_id")}/members/${text(form, "host_id")}`, {
      body: {
        weight: int(form, "weight"),
        priority: int(form, "priority"),
        daily_cap: int(form, "daily_cap") ?? null,
        weekly_cap: int(form, "weekly_cap") ?? null,
        paused_until: paused ? zonedToUtcIso(paused, "Asia/Tehran") : null,
      },
    }),
    t("saved"),
  );
}

export async function removeMember(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(
    await call("DELETE", `/v1/pools/${text(form, "pool_id")}/members/${text(form, "host_id")}`),
    t("memberRemoved"),
  );
}

export async function approveNoBusy(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(
    await call("PATCH", `/v1/pools/${text(form, "pool_id")}/members/${text(form, "host_id")}`, {
      body: { approve_no_busy: true },
    }),
    t("saved"),
  );
}

export async function saveTeamPage(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(
    await call("PATCH", "/v1/org/team-page", {
      body: {
        slug: text(form, "slug") ?? undefined,
        display_name: text(form, "display_name") ?? null,
        show_members: flag(form, "show_members"),
        team_page_enabled: flag(form, "team_page_enabled"),
      },
    }),
    t("saved"),
  );
}

export async function saveOrg(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(await call("GET", "/v1/org/settings"), t("saved")).then(async (r) => {
    if (!r.ok) return r;
    return settle(
      await call("PATCH", "/v1/org/settings", {
        body: {
          allowed_locations: list(form, "allowed_locations"),
          pool_strategy_default: text(form, "pool_strategy_default") ?? "balanced",
          guest_retention_months: int(form, "guest_retention_months") ?? 12,
        },
        headers: ifMatch(int(form, "version") ?? 1),
      }),
      t("saved"),
    );
  });
}

export async function addClosure(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  const dates = list(form, "dates")
    .flatMap((d) => d.split(/[,\s]+/))
    .filter(Boolean);
  return settle(
    await call("POST", "/v1/org/closures", {
      body: { title: text(form, "title"), dates, applies_to: text(form, "applies_to") ?? "team_event_types" },
    }),
    t("closureAdded"),
  );
}

export async function removeClosure(form: FormData): Promise<ActionResult> {
  const t = await getTranslations("team");
  return settle(await call("DELETE", `/v1/org/closures/${text(form, "id")}`), t("closureRemoved"));
}
