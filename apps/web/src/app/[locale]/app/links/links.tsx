"use client";

import { Alert } from "@resana/ui/alert";
import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { CopyButton } from "@resana/ui/copy-button";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { SectionTitle } from "@resana/ui/section-title";
import { NativeSelect } from "@resana/ui/select";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { formatter } from "@/lib/format";
import type { SchedulingLink } from "@/lib/types";
import { createLink, revokeLink, sendLink } from "./actions";

export function NewLink({ eventTypes }: { eventTypes: { id: string; title: string }[] }) {
  const t = useTranslations("links");
  const [made, setMade] = useState<{ url: string; holds: { start: string }[] } | null>(null);
  return (
    <Card className="space-y-4 p-5">
      <SectionTitle className="font-semibold">{t("new")}</SectionTitle>
      <ActionForm action={createLink} onSuccess={(r) => setMade(r.data ?? null)}>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label={t("eventType")} required>
            <NativeSelect name="event_type_id" required>
              {eventTypes.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.title}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label={t("candidateName")} optional>
            <Input name="prefill_name" />
          </Field>
          <Field label={t("reference")} optional hint={t("referenceHint")}>
            <Input name="external_ref" ltr placeholder="kadr:app_…" />
          </Field>
          <Field label={t("candidatePhone")} optional>
            <Input name="prefill_phone" ltr type="tel" />
          </Field>
          <Field label={t("candidateEmail")} optional>
            <Input name="prefill_email" ltr type="email" />
          </Field>
          <Field label={t("holds")} hint={t("holdsHint")}>
            <NativeSelect name="holds" defaultValue="3">
              {[0, 1, 2, 3].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label={t("ttl")}>
            <Input name="ttl_hours" ltr type="number" min={1} max={72} defaultValue={24} />
          </Field>
          <Field label={t("expires")}>
            <Input name="expires_in_days" ltr type="number" min={1} max={30} defaultValue={7} />
          </Field>
          <div className="self-end">
            <SubmitButton>{t("make")}</SubmitButton>
          </div>
        </div>
      </ActionForm>
      {made ? (
        <Alert tone="success" title={t("ready")}>
          <p className="break-all text-sm" dir="ltr">
            {made.url}
          </p>
          <div className="mt-2">
            <CopyButton text={made.url} label={t("copy")} />
          </div>
        </Alert>
      ) : null}
    </Card>
  );
}

export function LinkRow({ link, title, locale }: { link: SchedulingLink; title: string; locale: string }) {
  const t = useTranslations("links");
  const f = formatter(locale);
  return (
    <li className="space-y-2 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="min-w-0 flex-1 font-medium">
          {title}
          {link.external_ref ? (
            <span className="ms-2 text-sm font-normal text-muted" dir="ltr">
              {link.external_ref}
            </span>
          ) : null}
        </span>
        <Badge tone={link.status === "active" ? "success" : link.status === "used" ? "info" : "neutral"} dot>
          {t(`status.${link.status}`)}
        </Badge>
        <span className="text-sm text-muted">
          {t("until")} {f.date(link.expires_at)}
        </span>
      </div>
      {link.holds.length ? (
        <p className="text-sm text-muted tabular-nums">
          {t("held")}:{" "}
          {link.holds
            .filter((h) => h.status === "active")
            .map((h) => f.dateTime(h.start))
            .join(" · ") || "—"}
        </p>
      ) : null}
      {link.preferences?.length ? (
        <Alert tone="info" title={t("preference")}>
          {link.preferences
            .at(-1)
            ?.windows.map((w) => `${f.dateTime(w.start)} → ${f.time(w.end)}`)
            .join(" · ")}
        </Alert>
      ) : null}
      {link.status === "active" ? (
        <div className="flex flex-wrap gap-2">
          {link.url ? <CopyButton text={link.url} label={t("copy")} size="sm" /> : null}
          <ActionButton
            size="sm"
            variant="outline"
            action={sendLink}
            fields={{ id: link.id, locale }}
            disabled={link.sent_count >= 3}
          >
            {t("send")} ({f.number(link.sent_count)}/{f.number(3)})
          </ActionButton>
          <ActionButton
            size="sm"
            variant="danger-ghost"
            action={revokeLink}
            fields={{ id: link.id }}
            confirm={{ title: t("revokeTitle"), description: t("revokeBody"), label: t("revoke"), tone: "danger" }}
          >
            {t("revoke")}
          </ActionButton>
        </div>
      ) : null}
    </li>
  );
}
