import GuideArt from "@/components/guide-art";
import { FeatureMenu } from "@/components/feature-menu";
import { ProductGuide } from "@/components/product-guide";
import { LocaleSwitcher } from "@resana/ui/locale-switcher";
import { ThemeToggle } from "@resana/ui/theme";
import { Brand } from "@/components/brand";
import { SignInNotice } from "@/components/sign-in-notice";
import { ProductFigure } from "@/components/product-figure";
import { Button } from "@resana/ui/button";
import { ArrowLeft } from "lucide-react";
import { getTranslations, setRequestLocale } from "next-intl/server";

/** Public landing: what the product does, and one way in. */
export default async function Home({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("home");
  return (
    <main id="main" className="mx-auto min-h-dvh max-w-6xl px-5 pb-10">
      <header className="landing-top">
        <div className="flex items-center gap-3">
          <Brand />
        </div>
        <FeatureMenu />
        <div className="flex items-center gap-2">
          <LocaleSwitcher
            options={[
              { locale: "fa", href: "/" },
              { locale: "en", href: "/en" },
            ]}
          />
          <ThemeToggle />
        </div>
      </header>
      <SignInNotice fa={locale === "fa"} />
      <section className="product-hero">
        <div className="product-copy">
          <h1 className="tracking-display text-balance text-4xl font-bold sm:text-5xl">
            {locale === "fa" ? "وقت مصاحبه را با یک لینک هماهنگ کنید" : "Schedule an interview with one link"}
          </h1>
          <p className="max-w-prose text-pretty text-lg text-muted">{t("subtitle")}</p>
          <div className="flex flex-wrap gap-3">
            <Button asChild size="lg">
              {/* a full page load: the route handler redirects to "Sign in with Resana" */}
              <a href={`/api/auth/login?returnTo=${locale === "en" ? "/en" : ""}/app`}>
                {t("start")}
                <ArrowLeft aria-hidden className="ltr:rotate-180" />
              </a>
            </Button>
          </div>
        </div>
        <ProductFigure />
      </section>
      <ProductGuide fa={locale === "fa"} />
      <GuideArt locale={locale === "fa" ? "fa" : "en"} />
    </main>
  );
}
