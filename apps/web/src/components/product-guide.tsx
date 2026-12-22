import { ArrowLeft, Plus, CalendarClock, Link2, Video } from "lucide-react";
import { Link } from "@/i18n/navigation";

export function ProductGuide({ fa }: { fa: boolean }) {
  const steps = [
    {
      Icon: CalendarClock,
      title: fa ? "زمان‌های آزاد را مشخص کنید" : "Set your availability",
      description: fa
        ? "روزهای کاری، طول مصاحبه و فاصلهٔ بین دو جلسه را انتخاب کنید."
        : "Choose working days, interview length and time between meetings.",
    },
    {
      Icon: Link2,
      title: fa ? "یک لینک بفرستید" : "Share one link",
      description: fa
        ? "مهمان با تقویم شمسی و در منطقهٔ زمانی خودش ساعت مناسب را انتخاب می‌کند."
        : "Guests choose an opening in their own time zone with a Jalali calendar.",
    },
    {
      Icon: Video,
      title: fa ? "جلسه را هماهنگ نگه دارید" : "Keep plans in sync",
      description: fa
        ? "مهمان با لینک رزرو، جلسه را جابه‌جا یا لغو می‌کند. اتاق متصل در صحبت نیز به‌روز می‌شود."
        : "Guests can reschedule or cancel from the booking link. Connected Sohbat rooms follow the booking.",
    },
  ];
  return (
    <section className="product-guide" aria-labelledby="guide-title">
      <div>
        <h2 id="guide-title">{fa ? "از تقویم تا اتاق مصاحبه" : "From calendar to interview"}</h2>
        <p>
          {fa
            ? "با حساب رسانا تقویم خود را بسازید. اگر اتصال به صحبت فعال باشد، می‌توانید برای رزروها اتاق مصاحبه بگیرید."
            : "Set up your calendar with Resana. Connect Sohbat to reserve an interview room for each booking."}
        </p>
        <Link href="/app">
          {fa ? "ساخت صفحهٔ رزرو" : "Create a booking page"}
          <ArrowLeft aria-hidden className="size-5 ltr:rotate-180" />
        </Link>
      </div>
      <div>
        {steps.map(({ Icon, title, description }, index) => (
          <details key={title} open={index === 0}>
            <summary>
              <Icon aria-hidden />
              {title}
              <Plus aria-hidden />
            </summary>
            <p>{description}</p>
          </details>
        ))}
      </div>
    </section>
  );
}
