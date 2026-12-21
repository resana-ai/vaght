import { IntegrationMark } from "@/components/integration-mark";
import { Card } from "@resana/ui/card";
import { EmptyState } from "@resana/ui/empty-state";
import { Avatar } from "@resana/ui/avatar";
import { Clock, MapPin } from "lucide-react";
import { notFound, permanentRedirect } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Link } from "@/i18n/navigation";
import { BRAND_ID } from "@/lib/constants";
import { formatter } from "@/lib/format";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = { params: Promise<{ locale: string; username: string }> };
interface PageData {
  host: { username: string; display_name: string; headline: string | null; time_zone: string };
  event_types: PublicEventType[];
}

async function load(username: string): Promise<PageData> {
  const res = await pub<PageData>(`pages/${encodeURIComponent(username)}`);
  if (res.status === 301 && res.location) permanentRedirect(`/${res.location.split("/").pop()}`);
  if (res.status !== 200) notFound();
  return res.body;
}

export async function generateMetadata({ params }: Props) {
  const { username } = await params;
  const res = await pub<PageData>(`pages/${encodeURIComponent(username)}`);
  if (res.status !== 200) return {};
  return {
    title: res.body.host.display_name,
    description: res.body.host.headline ?? undefined,
    openGraph: { title: res.body.host.display_name, description: res.body.host.headline ?? undefined },
  };
}

export default async function HostPage({ params }: Props) {
  const { locale, username } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("host");
  const book = await getTranslations("book");
  const f = formatter(locale);
  const { host, event_types } = await load(username);
  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <header className="flex items-center gap-4">
        <Avatar name={host.display_name} size="lg" />
        <div>
          <h1 className="text-2xl font-bold">{host.display_name}</h1>
          {host.headline ? <p className="text-muted">{host.headline}</p> : null}
        </div>
      </header>
      {event_types.length === 0 ? (
        <Card>
          <EmptyState
            product={BRAND_ID}
            locale={f.locale}
            title={t("noEventTypes")}
            description={t("noEventTypesBody")}
          />
        </Card>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {event_types.map((e) => (
            <li key={e.id}>
              <Card interactive className="h-full">
                <Link
                  href={`/${host.username}/${e.slug}`}
                  className="flex h-full flex-col gap-2 p-4 focus-visible:outline-2 focus-visible:outline-ring"
                >
                  <span className="text-lg font-semibold">{e.title}</span>
                  {e.description ? <span className="line-clamp-2 text-sm text-muted">{e.description}</span> : null}
                  <span className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-1 pt-2 text-sm text-muted">
                    <span className="inline-flex items-center gap-1">
                      <Clock aria-hidden className="size-4" />
                      {e.durations.map((d) => f.digits(d)).join("/")} {book("minutes")}
                    </span>
                    {e.locations[0] ? (
                      <span className="inline-flex items-center gap-1">
                        <IntegrationMark
                          provider={e.locations[0].kind}
                          size={16}
                          fallback={<MapPin aria-hidden className="size-4" />}
                        />
                        {e.locations[0].label ?? book(`location.${e.locations[0].kind}`)}
                      </span>
                    ) : null}
                  </span>
                </Link>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
