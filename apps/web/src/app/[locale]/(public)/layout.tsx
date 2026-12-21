import { LoadingScreen } from "@resana/ui/loading";
import { LocaleSwitcher } from "@resana/ui/locale-switcher";
import { PublicShell } from "@resana/ui/app-shell";
import { ProductIcon } from "@resana/ui/product-icon";
import { ThemeToggle } from "@resana/ui/theme";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { type ReactNode, Suspense } from "react";
import { Link } from "@/i18n/navigation";
import { BRAND_ID } from "@/lib/constants";

/** Public booking pages: no sign-in, light, one column that grows to two on a wide screen. */
export default async function PublicLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("meta");
  const c = await getTranslations("common");
  return (
    <PublicShell
      width="lg"
      header={
        <>
          <Link href="/" className="flex items-center gap-2 font-bold" aria-label={t("name")}>
            <ProductIcon product={BRAND_ID} size={28} />
            <span>{t("name")}</span>
          </Link>
          <div className="flex items-center gap-1">
            <LocaleSwitcher
              options={[
                { locale: "fa", href: "/" },
                { locale: "en", href: "/en" },
              ]}
            />
            <ThemeToggle />
          </div>
        </>
      }
      footer={<>{t("poweredBy")}</>}
    >
      {/* the pages read the public API per request: stream them behind a placeholder */}
      <Suspense fallback={<LoadingScreen label={c("loading")} />}>{children}</Suspense>
    </PublicShell>
  );
}
