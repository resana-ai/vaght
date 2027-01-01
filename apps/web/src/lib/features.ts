import { CalendarClock, CalendarDays, Link2 } from "lucide-react";

export function guideIntro(fa: boolean) {
  return fa
    ? "با حساب رسانا برنامهٔ کاری خود را بسازید. اگر اتصال به صحبت فعال است، ابتدا بستهٔ مصاحبه را در صحبت منتشر کنید و سپس در وقت، «صحبت» را برای مکان جلسه انتخاب کنید."
    : "Set up your schedule with Resana. If Sohbat is enabled, publish an interview kit in Sohbat, then choose Sohbat as the meeting location in Vaght.";
}

export function features(fa: boolean) {
  return [
    {
      href: "/app/availability",
      Icon: CalendarClock,
      device: "availability" as const,
      label: fa ? "ساعت‌های کاری" : "Availability",
      instructions: fa
        ? "منطقهٔ زمانی را انتخاب کنید. برای هر روز کاری یک یا چند بازه بنویسید و روزهای تعطیل را خالی بگذارید. برای تاریخ‌های خاص استثنا ثبت کنید. در بخش تقویم‌ها، برای هر تقویم بیرونی که باید بررسی شود، «ساعت‌های پر این تقویم رزرو نشود» را روشن کنید."
        : "Choose your time zone. Enter one or more working periods per day, leave closed days blank and add exceptions for specific dates. In Calendars, turn on “Do not offer its busy hours” for each external calendar you want checked.",
    },
    {
      href: "/app/event-types",
      Icon: CalendarDays,
      device: "calendar" as const,
      label: fa ? "انواع جلسه" : "Event types",
      instructions: fa
        ? "مدت، حداقل زمان اطلاع‌رسانی، فاصلهٔ بین جلسه‌ها و مکان جلسه را انتخاب کنید. اگر مهمان چند گزینه دارد، اتاق صحبت فقط برای رزروی درخواست می‌شود که مهمان «صحبت» را انتخاب کند."
        : "Set the duration, minimum notice, buffers and meeting location. If guests have several options, Vaght requests a Sohbat room only when they choose Sohbat.",
    },
    {
      href: "/app/links",
      Icon: Link2,
      device: "booking" as const,
      label: fa ? "لینک رزرو" : "Booking links",
      instructions: fa
        ? "نوع جلسه را انتخاب کنید. لینک یک‌بارمصرف بسازید و کپی کنید یا برای ارسال، راه تماس مهمان را وارد کنید. مهمان بدون حساب کاربری وقت می‌گیرد و پس از تأیید می‌تواند با لینک مدیریت تا پیش از پایان مهلت، حداکثر سه بار زمان را تغییر دهد."
        : "Choose an event type. Create a single-use link and copy it, or enter the guest’s contact details to send it. Guests can book without an account. After confirmation, they can use their management link to reschedule up to three times before the deadline.",
    },
  ] as const;
}
