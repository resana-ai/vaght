"use client";

import { SkeletonCards } from "@resana/ui/skeleton";
import { useTranslations } from "next-intl";

/** Keep the dashboard shell navigable while the signed-in page loads its records. */
export default function Loading() {
  const t = useTranslations("common");
  return <SkeletonCards label={t("loading")} />;
}
