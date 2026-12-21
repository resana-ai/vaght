import { Suspense } from "react";
import "@resana/ui/fonts.css";
import "@/styles/globals.css";
import { UIProvider } from "@resana/ui/provider";
import { themeScript } from "@resana/ui/theme";
import { Toaster } from "@resana/ui/toast";
import { TooltipProvider } from "@resana/ui/tooltip";
import type { Metadata, Viewport } from "next";
import { notFound } from "next/navigation";
import { hasLocale, NextIntlClientProvider } from "next-intl";
import { getTranslations, setRequestLocale } from "next-intl/server";
import type { ReactNode } from "react";
import { routing } from "@/i18n/routing";
import { PRODUCT } from "@/lib/constants";
import { features } from "@/lib/features";

export function generateStaticParams() {
  return routing.locales.map((locale) => ({ locale }));
}

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: "meta" });
  return {
    title: { default: t("title"), template: `%s · ${t("name")}` },
    description: t("description"),
    applicationName: t("name"),
    icons: { icon: "/icon.svg", apple: "/apple-touch-icon.png" }, // from @resana/ui brand art
    manifest: "/manifest.webmanifest",
  };
}

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f6f6f6" },
    { media: "(prefers-color-scheme: dark)", color: "#090909" },
  ],
};

export default async function LocaleLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);
  const fa = locale === "fa";
  const to = fa ? "en" : "fa";
  return (
    <html
      lang={locale}
      dir={locale === "fa" ? "rtl" : "ltr"}
      data-product={PRODUCT}
      data-theme="dark"
      suppressHydrationWarning
    >
      <body className="min-h-dvh bg-bg font-sans text-fg antialiased">
        {/* Resolve the preference before visible content. Next owns the streaming document head. */}
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
        <Suspense
          fallback={
            <>
              <div role="status" className="booking-wait p-8">
                {fa ? "در حال بارگذاری…" : "Loading…"}
              </div>
              {/* A streamed page needs scripts to replace the placeholder. Only
                  public guidance is safe here, including on a booking link. */}
              <noscript>
                <main className="mx-auto max-w-xl space-y-5 p-5">
                  <header className="landing-top">
                    <h1 className="text-xl font-semibold">{fa ? "راهنمای وقت" : "Vaght guide"}</h1>
                    <a
                      className="inline-flex min-h-11 items-center px-2 underline"
                      href={fa ? "/en/docs" : "/docs"}
                      lang={to}
                      hrefLang={to}
                      referrerPolicy="no-referrer"
                    >
                      {fa ? "English" : "فارسی"}
                    </a>
                  </header>
                  <p className="text-sm text-muted">
                    {fa
                      ? "برای رزرو یا تغییر وقت، جاوااسکریپت را فعال کنید."
                      : "Enable JavaScript to book or reschedule a meeting."}
                  </p>
                  {features(fa).map(({ label, instructions, href }) => (
                    <section key={href} className="space-y-2">
                      <h2 className="font-semibold">{label}</h2>
                      <p className="text-sm leading-7">{instructions}</p>
                    </section>
                  ))}
                </main>
              </noscript>
            </>
          }
        >
          <NextIntlClientProvider locale={locale} timeZone="Asia/Tehran">
            <UIProvider locale={locale}>
              <TooltipProvider>
                {children}
                <Toaster />
              </TooltipProvider>
            </UIProvider>
          </NextIntlClientProvider>
        </Suspense>
      </body>
    </html>
  );
}
