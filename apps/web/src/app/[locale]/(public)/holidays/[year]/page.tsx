import { PageTitle } from "@resana/ui/page-art";
import { Suspense } from "react";
import { LoadingScreen } from "@resana/ui/loading";
import { CalendarPlus, ChevronLeft, ChevronRight } from "lucide-react";
import { notFound } from "next/navigation";
import { Link } from "@/i18n/navigation";
import { ProductScene } from "@/components/product-figure";
import { Button } from "@resana/ui/button";
import { Card } from "@resana/ui/card";
import { Badge } from "@resana/ui/badge";
import { SectionTitle } from "@resana/ui/section-title";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { formatter } from "@/lib/format";
import { pub } from "@/lib/pub";
import { MeetingPlanner } from "@/components/workbench";

type Props = { params: Promise<{ locale: string; year: string }>; searchParams: Promise<{ region?: string }> };
interface Data {
  year: number;
  region: string;
  items: { date: string; date_jalali: string; title_fa: string; title_en: string; kind: string; tentative: boolean }[];
  sudden: { id: string; dates: string[]; regions: string[]; cause: string; source_url: string; announced_at: string }[];
}

export async function generateMetadata({ params }: Props) {
  const { locale, year } = await params;
  const t = await getTranslations({ locale, namespace: "holidays" });
  return { title: t("title", { year }), description: t("description") };
}

export default function HolidaysPage(props: Props) {
  return (
    <Suspense fallback={<LoadingScreen label="…" />}>
      <Calendar {...props} />
    </Suspense>
  );
}

async function Calendar({ params, searchParams }: Props) {
  const { locale, year } = await params;
  const { region = "IR-THR" } = await searchParams;
  const value = Number(year);
  if (!/^[0-9]{4}$/.test(year) || value < 1300 || value > 1500 || !/^IR(?:-[A-Z0-9]{2,4})?$/.test(region)) notFound();
  setRequestLocale(locale);
  const t = await getTranslations("holidays");
  const f = formatter(locale);
  const res = await pub<Data>("holidays", { year, region }, true);
  if (res.status !== 200) throw new Error("Holiday calendar unavailable");
  const data = res.body;
  const fa = locale === "fa";
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <PageTitle className="text-2xl font-bold" device="meeting">
        {t("title", { year: f.digits(year) })}
      </PageTitle>
      <p className="text-muted">{t("description")}</p>
      <nav className="flex flex-wrap items-center justify-between gap-2" aria-label={fa ? "انتخاب سال" : "Select year"}>
        {value > 1300 && (
          <Button asChild variant="outline">
            <Link href={{ pathname: `/holidays/${value - 1}`, query: { region } }}>
              <ChevronRight aria-hidden className="ltr:rotate-180" /> {f.digits(value - 1)}
            </Link>
          </Button>
        )}
        <Button asChild>
          <a href={`/api/holidays/${year}/${region}`}>
            <CalendarPlus aria-hidden />
            {t("feed")}
          </a>
        </Button>
        {value < 1500 && (
          <Button asChild variant="outline">
            <Link href={{ pathname: `/holidays/${value + 1}`, query: { region } }}>
              {f.digits(value + 1)} <ChevronLeft aria-hidden className="ltr:rotate-180" />
            </Link>
          </Button>
        )}
      </nav>
      <MeetingPlanner
        issuedAt={new Date().toISOString()}
        key={year}
        year={value}
        fa={fa}
        published={!!data.items.length}
        closed={[...data.items.map((item) => item.date), ...data.sudden.flatMap((item) => item.dates)]}
      />
      {data.sudden.length ? (
        <Card className="space-y-2 p-4">
          <SectionTitle className="font-semibold">{t("sudden")}</SectionTitle>
          <ul className="space-y-1 text-sm">
            {data.sudden.map((s) => (
              <li key={s.id}>
                {s.dates.map((d) => f.date(d)).join("، ")} · {t(`cause.${s.cause}`)} ·{" "}
                <a className="text-accent underline" href={s.source_url} rel="noopener noreferrer">
                  {t("source")}
                </a>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}
      <Card>
        {data.items.length === 0 && (
          <div className="flex flex-col items-center gap-4 px-6 py-10 text-center">
            <div className="w-52">
              <ProductScene />
            </div>
            <SectionTitle className="text-xl font-bold">
              {fa ? "تقویم این سال هنوز منتشر نشده است" : "This year’s calendar has not been published yet"}
            </SectionTitle>
            <p className="max-w-md text-sm text-muted">
              {fa
                ? "برای دریافت تعطیلی‌ها پس از انتشار، تقویم را به برنامهٔ خود اضافه کنید."
                : "Subscribe to receive updates when the holiday list is published."}
            </p>
          </div>
        )}
        <ul className="divide-y divide-line">
          {data.items.map((h) => (
            <li key={h.date} className="flex items-center justify-between gap-3 p-3">
              <span>
                <span className="tabular-nums text-muted">{f.date(h.date)}</span> ·{" "}
                {locale === "en" && h.title_en ? h.title_en : h.title_fa}
              </span>
              {h.tentative ? (
                <Badge tone="warning">{t("tentative")}</Badge>
              ) : (
                <Badge tone="neutral">{t(`kind.${h.kind}`)}</Badge>
              )}
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
