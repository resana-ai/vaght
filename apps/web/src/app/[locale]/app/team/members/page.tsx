import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { get } from "@/lib/v";

type Props = { params: Promise<{ locale: string }> };
interface Member {
  user_id: string;
  name: string;
  role: string;
  host_id: string | null;
  username: string | null;
  time_zone: string | null;
  calendar_ready: boolean;
}

/** Who is ready to take interviews: a page, a connected calendar. Never what is in the calendar. */
export default async function MembersPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("team");
  const { items } = await get<{ items: Member[] }>("/v1/org/members");
  return (
    <>
      <PageHeader title={t("members")} description={t("membersDescription")} />
      <Card>
        <ul className="divide-y divide-line">
          {items.map((m) => (
            <li key={m.user_id} className="flex flex-wrap items-center gap-3 p-4">
              <span className="min-w-0 flex-1 font-medium">
                {m.name}
                <span className="ms-2 text-sm font-normal text-muted">{m.role}</span>
              </span>
              <span className="text-sm text-muted">{m.time_zone ?? "—"}</span>
              {m.host_id ? (
                <Badge tone="success" dot>
                  {t("hasPage")}
                </Badge>
              ) : (
                <Badge tone="warning">{t("noPage")}</Badge>
              )}
              {m.calendar_ready ? (
                <Badge tone="success" dot>
                  {t("calendarReady")}
                </Badge>
              ) : (
                <Badge tone="warning">{t("noBusy")}</Badge>
              )}
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
