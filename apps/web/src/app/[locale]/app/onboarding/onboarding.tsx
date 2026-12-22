"use client";

import { Card } from "@resana/ui/card";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { NativeSelect } from "@resana/ui/select";
import { useTranslations } from "next-intl";
import { ActionForm, SubmitButton, useFieldError } from "@/components/action-form";
import { createPage } from "./actions";

function Fields({ locale, publicUrl }: { locale: "fa" | "en"; publicUrl: string }) {
  const t = useTranslations("onboarding");
  const usernameError = useFieldError("username");
  const tz = typeof Intl !== "undefined" ? Intl.DateTimeFormat().resolvedOptions().timeZone : "Asia/Tehran";
  return (
    <div className="grid gap-4">
      <Field label={t("name")} required error={useFieldError("display_name")}>
        <Input name="display_name" required minLength={2} autoComplete="name" />
      </Field>
      <Field label={t("username")} required hint={t("usernameHint", { url: publicUrl || "…" })} error={usernameError}>
        <Input
          name="username"
          ltr
          required
          minLength={3}
          maxLength={30}
          pattern="[a-z0-9-]{3,30}"
          autoCapitalize="none"
        />
      </Field>
      <Field label={t("headline")} optional>
        <Input name="headline" maxLength={200} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t("kind")}>
          <NativeSelect name="kind" defaultValue="consult">
            <option value="consult">{t("kinds.consult")}</option>
            <option value="intro">{t("kinds.intro")}</option>
            <option value="interview">{t("kinds.interview")}</option>
          </NativeSelect>
        </Field>
        <Field label={t("slug")}>
          <Input name="slug" ltr defaultValue="consult" pattern="[a-z0-9-]{1,40}" />
        </Field>
      </div>
      <Field label={t("timeZone")}>
        <NativeSelect name="time_zone" defaultValue={tz === "Asia/Tehran" ? tz : "Asia/Tehran"}>
          {Array.from(
            new Set(["Asia/Tehran", tz, "Europe/Berlin", "Europe/London", "America/Toronto", "Asia/Dubai"]),
          ).map((z) => (
            <option key={z} value={z}>
              {z}
            </option>
          ))}
        </NativeSelect>
      </Field>
      <input type="hidden" name="locale" value={locale} />
      <p className="text-sm text-muted">{t("note")}</p>
      <SubmitButton>{t("create")}</SubmitButton>
    </div>
  );
}

export function Onboarding({ locale, publicUrl }: { locale: "fa" | "en"; publicUrl: string }) {
  return (
    <Card className="max-w-2xl p-5">
      <ActionForm action={createPage}>
        <Fields locale={locale} publicUrl={publicUrl} />
      </ActionForm>
    </Card>
  );
}
