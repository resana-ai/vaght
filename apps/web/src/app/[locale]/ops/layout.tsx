import { LoadingScreen } from "@resana/ui/loading";
import { PageHeader } from "@resana/ui/page-header";
import { redirect } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { type ReactNode, Suspense } from "react";
import { Brand } from "@/components/brand";
import { Link } from "@/i18n/navigation";
import { call } from "@/lib/v";

/**
 * The internal operations area: public holiday data, sudden closures, abuse reports. Only a person
 * with the staff-only `vaght.ops:write` scope gets through (the API answers 403 to everyone else).
 */
async function Guard({ children }: { children: ReactNode }) {
  const t = await getTranslations("ops");
  const probe = await call("GET", "/v1/ops/abuse-reports", { query: { status: "open" } });
  if (probe.status === 401) redirect("/api/auth/refresh");
  if (probe.status === 403) {
    return (
      <main id="main" className="mx-auto max-w-xl px-4 py-16">
        <PageHeader title={t("forbiddenTitle")} description={t("forbidden")} />
      </main>
    );
  }
  return (
    <main id="main" className="mx-auto max-w-5xl px-4 py-6">
      <header className="mb-6 flex flex-wrap items-center gap-4 border-b border-line pb-4">
        <Brand org={t("title")} />
        <nav aria-label={t("title")} className="flex gap-1 text-sm">
          {(["holidays", "closures", "abuse"] as const).map((k) => (
            <Link
              key={k}
              href={`/ops/${k}`}
              className="rounded-control px-3 py-1.5 text-muted hover:bg-surface-2 hover:text-ink"
            >
              {t(`nav.${k}`)}
            </Link>
          ))}
        </nav>
      </header>
      {children}
    </main>
  );
}

export default async function OpsLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  setRequestLocale(locale);
  const c = await getTranslations("common");
  return (
    <Suspense fallback={<LoadingScreen label={c("loading")} />}>
      <Guard>{children}</Guard>
    </Suspense>
  );
}
