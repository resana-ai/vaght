import { useTranslations } from "next-intl";
import type { LocationOption } from "@/lib/types";

/** Older phone bookings may not specify who should place the call. */
export function PhoneCall({ caller }: { caller: LocationOption["phone_by"] }) {
  const t = useTranslations("eventTypes");
  const book = useTranslations("book");
  if (caller === "host") return t("hostCalls");
  if (caller === "guest") return t("guestCalls");
  return book("location.phone");
}
