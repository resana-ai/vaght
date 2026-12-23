import { IntegrationMark } from "@/components/integration-mark";
import { Button } from "@resana/ui/button";
import { ArrowUpRight } from "lucide-react";
import { useTranslations } from "next-intl";
import { isSharedRoom, roomUrl } from "@/lib/meeting-locations";

type Props = {
  kind: string;
  status: string;
  url?: string;
  jitsiBase?: string;
};

/** Only confirmed participants see the joining action. Do not print room keys or passcodes. */
export function RoomAccess({ kind, status, url, jitsiBase }: Props) {
  const t = useTranslations("book");
  if (status !== "confirmed" || !isSharedRoom(kind)) return null;
  const target = roomUrl(kind, url, jitsiBase);
  const service = t(`location.${kind}`);
  return (
    <section className="flex flex-wrap items-center gap-3 rounded-lg border border-line p-4" aria-label={service}>
      <IntegrationMark provider={kind} size={24} />
      <div className="min-w-0 grow basis-32">
        <p className="text-sm font-semibold">{service}</p>
        <p className="mt-1 text-xs leading-5 text-muted">
          {target ? <bdi dir="ltr">{new URL(target).hostname}</bdi> : t("joinUnavailable")}
        </p>
      </div>
      {target && (
        <Button asChild>
          <a href={target} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
            {t("joinService", { service })} <ArrowUpRight size={16} aria-hidden />
          </a>
        </Button>
      )}
    </section>
  );
}
