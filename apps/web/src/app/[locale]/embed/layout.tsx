import { LoadingScreen } from "@resana/ui/loading";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { type ReactNode, Suspense } from "react";

/** The widget reads the public API per request: show a placeholder while it streams in. */
export default async function EmbedLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  setRequestLocale(locale);
  const c = await getTranslations("common");
  return <Suspense fallback={<LoadingScreen label={c("loading")} />}>{children}</Suspense>;
}
