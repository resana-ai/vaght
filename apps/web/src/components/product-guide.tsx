import { ArrowLeft, Plus, CalendarClock, Link2, Video } from "lucide-react";
import { Link } from "@/i18n/navigation";
import { guideIntro } from "@/lib/features";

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
        ? "مهمان در منطقهٔ زمانی خودش با تقویم شمسی یا میلادی زمان مناسب را انتخاب می‌کند."
        : "Guests choose a time in their own time zone using the Jalali or Gregorian calendar.",
    },
    {
      Icon: Video,
      title: fa ? "جلسه را هماهنگ نگه دارید" : "Keep plans in sync",
      description: fa
        ? "پس از تأیید، مهمان می‌تواند پیش از پایان مهلت با لینک مدیریت، جلسه را جابه‌جا یا لغو کند. پس از تغییر زمان، اطلاعات رزرو تازه را بررسی کنید."
        : "After confirmation, guests can use the management link to reschedule or cancel before the deadline. After a move, check the updated booking for meeting details.",
    },
  ];
  return (
    <section className="product-guide" aria-labelledby="guide-title">
      <div>
        <h2 id="guide-title">{fa ? "از تقویم تا اتاق مصاحبه" : "From calendar to interview"}</h2>
        <p>{guideIntro(fa)}</p>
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
