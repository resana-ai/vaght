import { Card } from "@resana/ui/card";
import { EmptyState } from "@resana/ui/empty-state";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton } from "@/components/action-form";
import { formatter } from "@/lib/format";
import { get } from "@/lib/v";
import { decideAbuse } from "../actions";

type Props = { params: Promise<{ locale: string }> };
interface Report {
  id: string;
  target_kind: string;
  target_id: string;
  reason: string;
  created_at: string;
}

export default async function AbusePage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("ops");
  const f = formatter(locale);
  const { items } = await get<{ items: Report[] }>("/v1/ops/abuse-reports", { status: "open" });
  return (
    <>
      <PageHeader title={t("abuse.title")} description={t("abuse.description")} />
      {items.length === 0 ? (
        <EmptyState product="vaght" title={t("abuse.empty")} />
      ) : (
        <div className="space-y-3">
          {items.map((r) => (
            <Card key={r.id} className="p-5">
              <p className="font-medium">
                <span dir="ltr">{r.target_id}</span> · {t(`abuse.kinds.${r.target_kind}`)}
              </p>
              <p className="mt-1 text-sm">{r.reason}</p>
              <p className="mt-1 text-xs text-muted">{f.dateTime(r.created_at)}</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <ActionButton size="sm" variant="outline" action={decideAbuse} fields={{ id: r.id, decision: "hide" }}>
                  {t("abuse.hide")}
                </ActionButton>
                <ActionButton
                  size="sm"
                  variant="danger"
                  action={decideAbuse}
                  fields={{ id: r.id, decision: "suspend" }}
                >
                  {t("abuse.suspend")}
                </ActionButton>
                <ActionButton size="sm" variant="ghost" action={decideAbuse} fields={{ id: r.id, decision: "dismiss" }}>
                  {t("abuse.dismiss")}
                </ActionButton>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
