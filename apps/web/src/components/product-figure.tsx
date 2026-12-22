"use client";

import { IsoFigure, type IsoStep } from "@resana/ui/iso";
import { type Device, deviceScene } from "@resana/ui/iso/devices";
import { renderScene, VIEW } from "@resana/ui/iso/engine";
import {
  ArrowLeft,
  CalendarCheck,
  CalendarDays,
  CalendarPlus,
  CalendarRange,
  ChartColumn,
  Clock3,
  Link2,
  Tags,
} from "lucide-react";
import { useLocale } from "next-intl";
import { useMemo } from "react";
import { Link } from "@/i18n/navigation";

type Text = readonly [en: string, fa: string];
interface Place {
  icon: IsoStep["icon"];
  device: Device;
  label: Text;
  description: Text;
}

/** The pages a picture can lead to, each drawn as its own device. */
export const destinations = {
  "/app": {
    icon: CalendarDays,
    device: "calendar",
    label: ["Create a booking page", "ساخت صفحهٔ رزرو"],
    description: ["Create your personal booking page.", "صفحهٔ شخصی رزروتان را بسازید."],
  },
  "/app/bookings": {
    icon: CalendarCheck,
    device: "booking",
    label: ["Bookings", "رزروها"],
    description: ["Open Bookings", "رفتن به رزروها"],
  },
  "/app/event-types": {
    icon: Tags,
    device: "tools",
    label: ["Event types", "انواع جلسه"],
    description: ["Open Event types", "رفتن به انواع جلسه"],
  },
  "/app/calendars": {
    icon: CalendarRange,
    device: "bridge",
    label: ["Calendars", "تقویم‌ها"],
    description: [
      "Connect the calendars that show when you are busy.",
      "تقویم‌هایی را وصل کنید که زمان‌های پر شما را نشان می‌دهند.",
    ],
  },
  "/app/availability": {
    icon: Clock3,
    device: "availability",
    label: ["Availability", "ساعت‌های کاری"],
    description: ["Choose which hours can be booked.", "ساعت‌های آزاد تقویم را مشخص کنید."],
  },
  "/app/links": {
    icon: Link2,
    device: "network",
    label: ["Booking links", "لینک‌های رزرو"],
    description: ["Open Booking links", "رفتن به لینک‌های رزرو"],
  },
  "/app/reports": {
    icon: ChartColumn,
    device: "report",
    label: ["Reports", "گزارش‌ها"],
    description: ["Open Reports", "رفتن به گزارش‌ها"],
  },
  "/app/event-types/new": {
    icon: CalendarPlus,
    device: "approval",
    label: ["New event type", "جلسهٔ تازه"],
    description: ["Open New event type", "رفتن به جلسهٔ تازه"],
  },
} as const satisfies Record<string, Place>;
export type Destination = keyof typeof destinations;

const HOME: readonly Destination[] = ["/app", "/app/calendars", "/app/availability"];
const PANEL: readonly Destination[] = ["/app/event-types/new", "/app/availability"];
const placed = (places: readonly Destination[]) =>
  deviceScene(places.map((id) => ({ id, device: destinations[id].device })));

/** The pages of this section as a scene. Its pieces answer to the pointer; its buttons lead to the pages they show. */
export function ProductFigure({
  panel = false,
  links = panel ? PANEL : HOME,
}: {
  panel?: boolean;
  links?: readonly Destination[];
}) {
  const fa = useLocale() === "fa";
  const pick = (text: Text) => text[fa ? 1 : 0];
  const key = links.join();
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the pages, not the array around them, make the scene
  const scene = useMemo(() => placed(links), [key]);
  return (
    <IsoFigure
      scene={scene}
      size={panel ? "panel" : "hero"}
      label={fa ? "تصویر تعاملی" : "Interactive picture"}
      steps={links.map((href) => ({
        id: href,
        href,
        icon: destinations[href].icon,
        label: pick(destinations[href].label),
        description: pick(destinations[href].description),
      }))}
      renderLink={(step) => (
        <Link className="product-step" href={step.href as Destination}>
          <step.icon aria-hidden className="size-4" />
          {step.label}
          <ArrowLeft aria-hidden className="size-4 ltr:rotate-180" />
        </Link>
      )}
    />
  );
}

const still = renderScene(placed(HOME));

/** The same scene as a still picture. */
export function ProductScene({ className = "" }: { className?: string }) {
  return (
    <svg
      aria-hidden
      className={`iso-scene ${className}`}
      viewBox={`0 0 ${VIEW[0]} ${VIEW[1]}`}
      dangerouslySetInnerHTML={{ __html: still }}
    />
  );
}
