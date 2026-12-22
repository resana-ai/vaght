import { ProductFigure } from "@/components/product-figure";
import { Card } from "@resana/ui/card";
import { EmptyState } from "@resana/ui/empty-state";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { BRAND_ID } from "@/lib/constants";
import { formatter } from "@/lib/format";
import type { EventType, Page, SchedulingLink } from "@/lib/types";
import { get } from "@/lib/v";
import { LinkRow, NewLink } from "./links";

type Props = { params: Promise<{ locale: string }> };

export default async function LinksPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("links");
  const f = formatter(locale);
  const [types, links] = await Promise.all([
    get<Page<EventType>>("/v1/event-types", { limit: 100 }),
    get<Page<SchedulingLink>>("/v1/scheduling-links", { limit: 100 }),
  ]);
  const titles = new Map(types.items.map((e) => [e.id, e.title]));
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader title={t("title")} description={t("description")} />
        <ProductFigure panel links={["/app/event-types", "/app/bookings"]} />
      </div>
      <div className="space-y-6">
        <NewLink
          eventTypes={types.items.filter((e) => e.status !== "archived").map((e) => ({ id: e.id, title: e.title }))}
        />
        <Card>
          {links.items.length === 0 ? (
            <EmptyState product={BRAND_ID} locale={f.locale} compact title={t("empty")} description={t("emptyBody")} />
          ) : (
            <ul className="divide-y divide-line">
              {links.items.map((l) => (
                <LinkRow key={l.id} link={l} title={titles.get(l.event_type_id) ?? ""} locale={locale} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}
