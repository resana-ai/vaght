import { ProductFigure } from "@/components/product-figure";
import { crumbLink } from "@/components/app-link";
import { PageHeader } from "@resana/ui/page-header";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { getMe, meetingAccess } from "@/lib/session";
import type { Schedule } from "@/lib/types";
import { get } from "@/lib/v";
import { createEventType } from "../actions";
import { EventTypeForm } from "../event-type-form";

export default async function NewEventType({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("eventTypes");
  const me = await getMe();
  const schedules = me?.host ? (await get<{ items: Schedule[] }>("/v1/schedules")).items : [];
  return (
    <>
      <div className="workspace-intro section-intro">
        <PageHeader
          title={t("new")}
          renderLink={crumbLink}
          breadcrumbs={[{ label: t("title"), href: "/app/event-types" }]}
        />
        <ProductFigure panel links={["/app/event-types", "/app/availability"]} />
      </div>
      <EventTypeForm schedules={schedules} access={await meetingAccess(me)} action={createEventType} />
    </>
  );
}
