"use client";

import { RefineFor, type RefineAction } from "@resana/ui/refine";
import { useLocale } from "next-intl";

/** Help with the wording of one field of the form this stands in. Nothing changes until the person accepts it. */
export function Refine(props: { target: string; surface: string; field: string; actions?: RefineAction[] }) {
  const locale = useLocale() === "fa" ? "fa" : "en";
  return <RefineFor product="vaght" locale={locale} endpoint="/api/copilot" {...props} />;
}
