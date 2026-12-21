import { ProductFigure } from "@/components/product-figure";
import { filtered, ListFilters } from "@/components/list-filters-server";
import { ListPager } from "@/components/list-pager";
import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { EmptyState } from "@resana/ui/empty-state";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Link } from "@/i18n/navigation";
import { BRAND_ID } from "@/lib/constants";
import { formatter } from "@/lib/format";
import { getMe } from "@/lib/session";
import type { Booking, Page } from "@/lib/types";
import { locationKinds } from "@/lib/meeting-locations";
import { get } from "@/lib/v";
import { bookingQuery } from "./booking-query";

type Props = { params: Promise<{ locale: string }>; searchParams: Promise<Record<string, string | undefined>> };
const TONE: Record<string, "success" | "warning" | "danger" | "neutral"> = {
  confirmed: "success",
  pending_approval: "warning",
  pending_payment: "warning",
  expired: "neutral",
  cancelled: "danger",
  rescheduled: "neutral",
  completed: "neutral",
  no_show: "danger",
};

export default async function BookingsPage({ params, searchParams }: Props) {
  const { locale } = await params;
  const sp = await searchParams;
  const { status, scope, first, query, tab } = bookingQuery(sp, new Date().toISOString());
  setRequestLocale(locale);
  const t = await getTranslations("bookings");
  const me = await getMe();
  const f = formatter(locale, { cal: me?.host?.calendar_system, tz: me?.host?.time_zone });
  const fa = locale === "fa";
  const {
    items: sorted,
    next_cursor: next,
    total,
  } = await get<Page<Booking> & { total: number }>("/v1/bookings", query);
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader title={t("title")} description={t("description")} />
        <ProductFigure panel links={["/app/calendars", "/app/availability"]} />
      </div>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <nav aria-label={t("filter")} className="flex flex-wrap gap-1">
          {(["upcoming", "past", "cancelled"] as const).map((s) => (
            <Link
              key={s}
              href={{ pathname: "/app/bookings", query: { ...tab, status: s } }}
              className={`inline-flex min-h-11 items-center rounded-control px-3 py-1.5 text-sm ${status === s ? "bg-surface-2 font-semibold" : "text-muted hover:bg-surface-2"}`}
              aria-current={status === s ? "page" : undefined}
            >
              {t(`filters.${s}`)}
            </Link>
          ))}
        </nav>
        {me?.can_coordinate ? (
          <nav aria-label={t("scope")} className="ms-auto flex gap-1">
            {(["mine", "team"] as const).map((s) => (
              <Link
                key={s}
                href={{ pathname: "/app/bookings", query: { ...tab, scope: s } }}
                aria-current={scope === s ? "page" : undefined}
                className={`inline-flex min-h-11 items-center rounded-control px-3 py-1.5 text-sm ${scope === s ? "bg-surface-2 font-semibold" : "text-muted hover:bg-surface-2"}`}
              >
                {t(`scopes.${s}`)}
              </Link>
            ))}
          </nav>
        ) : null}
      </div>
      {status === "cancelled" ? <p className="mb-3 text-sm text-muted">{t("closedSummary")}</p> : null}
      <Card>
        {sorted.length === 0 && !filtered(sp, ["status", "scope"]) ? (
          <EmptyState product={BRAND_ID} locale={f.locale} title={t("empty")} description={t("emptyBody")} />
        ) : (
          <div className="p-3">
            <ListFilters
              key={status + "-" + scope}
              fa={fa}
              title={fa ? "جست‌وجوی رزروها" : "Find bookings"}
              search={fa ? "مهمان، رویداد یا شناسه" : "Guest, event or reference"}
              selects={[
                {
                  name: "location",
                  label: fa ? "محل برگزاری" : "Meeting location",
                  options: locationKinds.map((value) => ({
                    value,
                    label: t.has(`location.${value}`) ? t(`location.${value}`) : value,
                  })),
                },
                {
                  name: "conflict",
                  label: fa ? "تداخل تقویم" : "Calendar conflict",
                  options: [
                    { value: "true", label: fa ? "تداخل دارد" : "Conflict" },
                    { value: "false", label: fa ? "بدون تداخل" : "No conflict" },
                  ],
                },
              ]}
              maximum={{ name: "max_minutes", label: fa ? "حداکثر دقیقه" : "Max minutes" }}
              sorts={[
                {
                  value: first,
                  label:
                    status === "upcoming"
                      ? fa
                        ? "نزدیک‌ترین قرار"
                        : "Next meeting first"
                      : fa
                        ? "تازه‌ترین قرار"
                        : "Latest meeting first",
                },
                { value: first === "start" ? "-start" : "start", label: fa ? "برعکس" : "The other way round" },
                { value: "duration", label: fa ? "کوتاه‌ترها" : "Shortest first" },
                { value: "-duration", label: fa ? "طولانی‌ترها" : "Longest first" },
              ]}
              total={total}
            >
              <ul className="divide-y divide-line">
                {sorted.map((b) => (
                  <li key={b.id}>
                    <Link
                      href={`/app/bookings/${b.id}`}
                      className="flex flex-wrap items-center gap-3 p-4 hover:bg-surface-2"
                    >
                      <span className="w-full tabular-nums text-muted sm:w-44">{f.dateTime(b.start)}</span>
                      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                        <span className="font-medium">{b.event_type.title}</span> · {b.guest.name ?? t("deletedGuest")}
                        {scope === "team" ? ` · ${b.hosts.map((h) => h.display_name).join("، ")}` : ""}
                      </span>
                      {b.external_ref ? (
                        <Badge tone="neutral">
                          <span dir="ltr">{b.external_ref}</span>
                        </Badge>
                      ) : null}
                      {b.conflict ? <Badge tone="warning">{t("conflict")}</Badge> : null}
                      <Badge tone={TONE[b.status] ?? "neutral"} dot>
                        {t(`status.${b.status}`)}
                      </Badge>
                    </Link>
                  </li>
                ))}
              </ul>
              <ListPager fa={fa} path="/app/bookings" params={sp} next={next} />
            </ListFilters>
          </div>
        )}
      </Card>
    </>
  );
}
