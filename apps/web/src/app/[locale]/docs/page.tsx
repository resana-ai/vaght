import GuideArt from "@/components/guide-art";
import { GuideBrowser } from "@/components/guide-browser";
import { setRequestLocale } from "next-intl/server";
import { LocaleSwitcher } from "@resana/ui/locale-switcher";
import { ThemeToggle } from "@resana/ui/theme";
import { Brand } from "@/components/brand";
import { FeatureMenu } from "@/components/feature-menu";

import { Link } from "@/i18n/navigation";

type Props = { params: Promise<{ locale: string }> };

export async function generateMetadata({ params }: Props) {
  return { title: (await params).locale === "fa" ? "راهنمای استفاده" : "Product guide" };
}

export default async function Docs({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const fa = locale === "fa";

  return (
    <div className="mx-auto max-w-7xl px-5 pb-20">
      <header className="landing-top">
        <Link href="/" className="flex items-center gap-3">
          <Brand />
        </Link>
        <FeatureMenu />
        <div className="flex items-center gap-1">
          <LocaleSwitcher
            options={[
              { locale: "fa", href: "/docs" },
              { locale: "en", href: "/en/docs" },
            ]}
          />
          <ThemeToggle />
        </div>
      </header>
      <main id="main">
        <GuideBrowser
          title={fa ? "از تقویم تا اتاق مصاحبه" : "From calendar to interview"}
          description={
            fa
              ? "با حساب رسانا تقویم خود را بسازید. اگر اتصال به صحبت فعال باشد، می‌توانید برای رزروها اتاق مصاحبه بگیرید."
              : "Set up your calendar with Resana. Connect Sohbat to reserve an interview room for each booking."
          }
        />
        <GuideArt locale={fa ? "fa" : "en"} />
      </main>
    </div>
  );
}
