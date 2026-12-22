import { ProductFigure } from "@/components/product-figure";
import { filtered, listQuery, ListFilters } from "@/components/list-filters-server";
import { ListPager } from "@/components/list-pager";
import { Badge } from "@resana/ui/badge";
import { Button } from "@resana/ui/button";
import { Card } from "@resana/ui/card";
import { EmptyState } from "@resana/ui/empty-state";
import { PageHeader } from "@resana/ui/page-header";
import { Plus } from "lucide-react";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Link } from "@/i18n/navigation";
import { BRAND_ID } from "@/lib/constants";
import { formatter } from "@/lib/format";
import type { EventType, Page } from "@/lib/types";
import { get } from "@/lib/v";

type Props = { params: Promise<{ locale: string }>; searchParams: Promise<Record<string, string | undefined>> };

export default async function EventTypesPage({ params, searchParams }: Props) {
  const { locale } = await params;
  const sp = await searchParams;
  setRequestLocale(locale);
  const t = await getTranslations("eventTypes");
  const fa = locale === "fa";
  const f = formatter(locale);
  const {
    items,
    next_cursor: next,
    total,
  } = await get<Page<EventType> & { total: number }>("/v1/event-types", {
    ...listQuery(sp, ["q", "status", "owner", "minutes", "sort", "cursor"]),
    limit: 50,
  });
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader
          title={t("title")}
          description={t("description")}
          actions={
            <Button asChild>
              <Link href="/app/event-types/new">
                <Plus aria-hidden />
                {t("new")}
              </Link>
            </Button>
          }
        />
        <ProductFigure panel links={["/app/bookings", "/app/links"]} />
      </div>
      <Card>
        {items.length === 0 && !filtered(sp) ? (
          <EmptyState
            product={BRAND_ID}
            locale={f.locale}
            title={t("empty")}
            description={t("emptyBody")}
            actions={
              <Button asChild>
                <Link href="/app/event-types/new">
                  <Plus aria-hidden /> {t("new")}
                </Link>
              </Button>
            }
          />
        ) : (
          <div className="p-3">
            <ListFilters
              fa={fa}
              title={fa ? "جست‌وجوی نوع رویداد" : "Find an event type"}
              search={fa ? "عنوان یا آدرس" : "Title or slug"}
              selects={[
                {
                  name: "status",
                  label: fa ? "وضعیت" : "Status",
                  options: (["active", "hidden", "archived"] as const).map((value) => ({
                    value,
                    label: t(`statuses.${value}`),
                  })),
                },
                {
                  name: "owner",
                  label: fa ? "مالک" : "Owner",
                  options: [
                    { value: "me", label: fa ? "شخصی" : "Personal" },
                    { value: "team", label: fa ? "تیم" : "Team" },
                  ],
                },
                {
                  name: "minutes",
                  label: fa ? "مدت به دقیقه" : "Length in minutes",
                  options: [15, 20, 30, 45, 60, 90, 120].map((n) => ({ value: String(n), label: f.digits(n) })),
                },
              ]}
              sorts={[
                { value: "-created", label: fa ? "تازه‌ترها" : "Newest first" },
                { value: "created", label: fa ? "قدیمی‌ترها" : "Oldest first" },
                { value: "title", label: fa ? "عنوان" : "Title" },
              ]}
              total={total}
            >
              <ul className="divide-y divide-line">
                {items.map((e) => (
                  <li key={e.id}>
                    <Link
                      href={`/app/event-types/${e.id}`}
                      className="flex flex-wrap items-center gap-3 p-4 hover:bg-surface-2"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="font-medium">{e.title}</span>
                        <span className="block text-sm text-muted tabular-nums" dir="ltr">
                          /{e.slug}
                        </span>
                      </span>
                      <span className="text-sm text-muted">
                        {e.durations.map((d) => f.digits(d)).join("/")} {t("min")}
                      </span>
                      {e.owner === "team" ? <Badge tone="info">{t(`team.${e.kind}`)}</Badge> : null}
                      <Badge tone={e.status === "active" ? "success" : "neutral"} dot>
                        {t(`statuses.${e.status}`)}
                      </Badge>
                    </Link>
                  </li>
                ))}
              </ul>
              <ListPager fa={fa} path="/app/event-types" params={sp} next={next} />
            </ListFilters>
          </div>
        )}
      </Card>
    </>
  );
}
