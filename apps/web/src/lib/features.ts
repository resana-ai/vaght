import { CalendarClock, CalendarDays, Link2 } from "lucide-react";

export function features(fa: boolean) {
  return [
    {
      href: "/app/availability",
      Icon: CalendarClock,
      device: "availability" as const,
      label: fa ? "ساعت‌های کاری" : "Availability",
      instructions: fa
        ? "منطقهٔ زمانی را انتخاب کنید و یک بازهٔ کاری برای هر روز ثبت کنید. برای روزهای خاص بازهٔ متفاوتی تعیین کنید. تقویم‌های متصل، زمان‌های اشغال‌شده را از رزرو خارج می‌کنند."
        : "Choose your time zone and enter working hours by day. Set date-specific exceptions as needed. Connected calendars block times you are already busy.",
    },
    {
      href: "/app/event-types",
      Icon: CalendarDays,
      device: "calendar" as const,
      label: fa ? "انواع جلسه" : "Event types",
      instructions: fa
        ? "برای هر نوع مصاحبه، مدت، حداقل زمان اطلاع‌رسانی و فاصلهٔ بین جلسه‌ها را ثبت کنید. برای اتاق صحبت، مدیر سازمان باید اتصال را فعال کرده باشد."
        : "Set the duration, minimum notice and buffers for each interview. A Sohbat room requires the integration to be enabled by your administrator.",
    },
    {
      href: "/app/links",
      Icon: Link2,
      device: "booking" as const,
      label: fa ? "لینک رزرو" : "Booking links",
      instructions: fa
        ? "نوع جلسه را انتخاب کنید و لینک رزرو را برای مهمان بفرستید. مهمان بدون حساب کاربری زمان را انتخاب می‌کند و می‌تواند از لینک تأیید، آن را تغییر دهد."
        : "Choose an event type and send a booking link. Guests can pick a time without an account and reschedule from their confirmation link.",
    },
  ] as const;
}
