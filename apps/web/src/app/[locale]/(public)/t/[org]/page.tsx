import { PageTitle } from "@resana/ui/page-art";
import { Card } from "@resana/ui/card";
import { Clock } from "lucide-react";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Link } from "@/i18n/navigation";
import { formatter } from "@/lib/format";
import { pub } from "@/lib/pub";
import type { PublicEventType } from "@/lib/types";

type Props = { params: Promise<{ locale: string; org: string }> };

export default async function TeamPage({ params }: Props) {
  const { locale, org } = await params;
  setRequestLocale(locale);
  const book = await getTranslations("book");
  const f = formatter(locale);
  const res = await pub<{
    team: { slug: string; display_name: string | null };
    event_types: PublicEventType[];
    members?: { display_name: string }[];
  }>(`teams/${encodeURIComponent(org)}`);
  if (res.status !== 200) notFound();
  const { team, event_types, members } = res.body;
  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <PageTitle className="text-2xl font-bold" device="people">
        {team.display_name ?? team.slug}
      </PageTitle>
      <ul className="grid gap-3 sm:grid-cols-2">
        {event_types.map((e) => (
          <li key={e.id}>
            <Card interactive className="h-full">
              <Link href={`/t/${team.slug}/${e.slug}`} className="flex h-full flex-col gap-2 p-4">
                <span className="text-lg font-semibold">{e.title}</span>
                <span className="inline-flex items-center gap-1 text-sm text-muted">
                  <Clock aria-hidden className="size-4" />
                  {e.durations.map((d) => f.digits(d)).join("/")} {book("minutes")}
                </span>
              </Link>
            </Card>
          </li>
        ))}
      </ul>
      {members?.length ? <p className="text-sm text-muted">{members.map((m) => m.display_name).join("، ")}</p> : null}
    </div>
  );
}
