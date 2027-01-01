import { PageHeader } from "@resana/ui/page-header";
import { redirect } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { getMe } from "@/lib/session";
import { Onboarding } from "./onboarding";

type Props = { params: Promise<{ locale: string }> };

export default async function OnboardingPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const me = await getMe();
  if (me?.host) redirect(locale === "en" ? "/en/app" : "/app");
  const t = await getTranslations("onboarding");
  return (
    <>
      <PageHeader title={t("title")} description={t("description")} />
      <Onboarding locale={locale === "en" ? "en" : "fa"} publicUrl={me?.public_url ?? ""} />
    </>
  );
}
