"use client";

import { IntegrationMark } from "@/components/integration-mark";
import { Button } from "@resana/ui/button";
import { ArrowUpRight, RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState, useTransition } from "react";
import { roomUrl } from "@/lib/meeting-locations";
import { meetUrl } from "@/lib/google-calendar";

type Snapshot = {
  status: string;
  calendar_write?: string;
  location?: { kind: string; url?: string };
};

type Props = {
  provider?: "meet" | "zoom_managed";
  url?: string;
  write?: string;
  guestToken?: string;
  host?: boolean;
};

const delays = [2500, 5000, 10000, 15000, 30000];

/** Check only existing confirmed bookings. A refresh never creates a booking or calendar event. */
export function MeetAccess({ provider = "meet", url, write, guestToken, host = false }: Props) {
  const zoom = provider === "zoom_managed";
  const locale = useLocale();
  const t = useTranslations("calendars");
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [pending, start] = useTransition();
  const [latest, setLatest] = useState<Snapshot>();
  const changed = latest && (latest.status !== "confirmed" || latest.location?.kind !== provider);
  const failed = (latest?.calendar_write ?? write) === "failed";
  const raw = latest?.location?.url ?? url;
  const join = !failed && !changed ? (zoom ? roomUrl("zoom", raw) : meetUrl(raw)) : null;
  const delayed = step >= delays.length;
  const waiting = !raw && !changed && !failed;
  const endpoint = guestToken && /^[A-Za-z0-9._~-]+$/.test(guestToken) ? "/api/v/bookings/" + guestToken : null;

  const check = useCallback(
    (signal?: AbortSignal) => {
      start(async () => {
        try {
          if (!host && endpoint) {
            const response = await fetch(endpoint, { signal, cache: "no-store", referrerPolicy: "no-referrer" });
            if (response.ok) {
              const result = (await response.json()) as Snapshot;
              if (!signal?.aborted) setLatest(result);
            } else if ([404, 410].includes(response.status) && !signal?.aborted) {
              setLatest({ status: "unavailable" });
            }
          } else {
            router.refresh();
          }
        } catch {
          // Temporary network errors leave the existing booking intact.
        } finally {
          if (!signal?.aborted) setStep((n) => n + 1);
        }
      });
    },
    [endpoint, host, router],
  );

  useEffect(() => {
    if (!waiting || delayed) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => check(controller.signal), delays[step]);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [check, delayed, step, waiting]);

  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line p-4" role="status">
      <IntegrationMark provider={provider} size={24} />
      <div className="min-w-0 grow basis-40">
        <p dir="ltr" className="w-fit text-sm font-medium">
          {zoom ? "Zoom" : "Google Meet"}
        </p>
        {!join && (
          <p className="mt-1 text-sm leading-6 text-muted">
            {changed
              ? t("meetChanged")
              : failed
                ? host
                  ? zoom
                    ? t("zoomHostFailed")
                    : t("meetHostFailed")
                  : t("meetFailed")
                : raw
                  ? t("invalidMeet")
                  : delayed
                    ? t("meetDelayed")
                    : zoom
                      ? t("zoomWaiting")
                      : t("meetWaiting")}
          </p>
        )}
      </div>
      {join ? (
        <Button asChild>
          <a href={join} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
            {zoom ? t("joinZoom") : t("joinMeet")} <ArrowUpRight size={15} aria-hidden />
          </a>
        </Button>
      ) : host && failed && !zoom ? (
        <a href={locale === "en" ? "/en/app/calendars" : "/app/calendars"} className="text-sm underline">
          {t("meetSettings")}
        </a>
      ) : (
        !changed &&
        !raw && (
          <Button type="button" variant="outline" size="sm" disabled={pending} onClick={() => check()}>
            <RefreshCw size={15} aria-hidden />
            {pending ? t("meetBusy") : t("meetCheck")}
          </Button>
        )
      )}
    </div>
  );
}
