# وقت · امکانات

[معرفی](index.md) · **امکانات** · [دستیار و عامل‌ها](agents.md) · [رابط‌ها](interfaces.md) · [راه‌اندازی](deployment.md) · [English](../en/features.md)

برای مرور نمونه‌کار ۳۰ دقیقه وقت و ده دقیقه فاصله بگذارید. منطقهٔ زمانی را از دید مهمان ببینید، یک وقت بگیرید و پس از جابه‌جایی آزاد شدن زمان قبلی را بررسی کنید.

<p align="center"><img src="../figures/features.svg" alt="آغاز کار و راهنماها" width="496"></p>

| راهنما | پیش از شروع |
| --- | --- |
| [ساخت صفحهٔ رزرو](features.md#topic-host-profile) | میزبان پس از ورود به سازمان، در «وقت» از صفحهٔ راه‌اندازی شروع می‌کند. |
| [ساعت‌های کاری](features.md#topic-availability) | میزبان پس از ساخت پروفایل رزرو، بخش «زمان‌های آزاد» را باز می‌کند. |
| [قواعد رزرو جلسه](features.md#topic-event-types) | میزبان با یک برنامهٔ کاری فعال به «انواع جلسه ← جلسهٔ جدید» می‌رود. |
| [بررسی تداخل با گوگل](features.md#topic-calendar-conflicts) | اگر مدیر اتصال گوگل را در رسانا و وقت فعال کرده باشد، میزبان به «تقویم‌ها ← تقویم گوگل» می‌رود. |
| [ساخت لینک گوگل میت](features.md#topic-google-meet) | میزبان به اتصال فعال تقویم گوگل با مجوز ثبت رویداد و اجازهٔ استفاده از میت در تیم نیاز دارد. |
| [ساخت خودکار جلسهٔ زوم](features.md#topic-managed-zoom) | در «انواع جلسه»، میزبان شخصی به حساب زوم ثبت‌شده در رسانا، سرویس فعال زوم خودکار و مجوز تیم نیاز دارد. |
| [اتاق جیتسی](features.md#topic-jitsi-meet) | مدیر آدرس امن سرور جیتسی را تنظیم می‌کند و در «تیم ← صفحهٔ رزرو» اجازهٔ استفاده می‌دهد. میزبان وارد «انواع جلسه» می‌شود. |
| [استفاده از لینک زوم یا تیمز](features.md#topic-existing-video-links) | میزبان باید لینک شرکت در جلسهٔ زوم یا مایکروسافت تیمز را داشته باشد و تیم استفاده از آن سرویس را مجاز کرده باشد. |
| [دعوت اختصاصی](features.md#topic-private-links) | میزبان پس از انتشار نوع جلسه به بخش «لینک‌ها» می‌رود. |
| [پیدا کردن جلسه‌ای که میزبان آن هستید](features.md#topic-host-bookings) | با حساب میزبان وارد شوید و «رزروها» را باز کنید. اگر به هماهنگی رزروهای تیم دسترسی دارید، «رزروهای من» یا «همهٔ تیم» را انتخاب کنید. |
| [مدیریت رزرو مهمان](features.md#topic-guest-changes) | مهمان با لینک خصوصی مدیریت رزرو وارد می‌شود. |

![وقت](../../images/workspace.png)

هر رزرو در وقت یک میزبان، بازهٔ آزاد و مهمان دارد. پیش از اشتراک پیوند جلسه، منطقهٔ زمانی و اتصال تقویم را بررسی کنید.

<a id="topic-host-profile"></a>

## ساخت صفحهٔ رزرو

<p align="center"><img src="../figures/guide-host-profile.svg" alt="ساخت صفحهٔ رزرو" width="496"></p>

میزبان پس از ورود به سازمان، در «وقت» از صفحهٔ راه‌اندازی شروع می‌کند.

### مراحل انجام

1. نام کاربری، نام نمایشی، زبان و منطقهٔ زمانی را انتخاب کنید.
2. نوع اولین جلسه و آدرس صفحه را مشخص کنید.

### نمونهٔ عملی

سارا صفحهٔ شخصی خود را برای جلسه‌های معارفهٔ ۲۰ دقیقه‌ای می‌سازد. نام کاری‌اش را می‌نویسد، فارسی را انتخاب می‌کند و منطقهٔ زمانی تهران را می‌گذارد.

نشانی را در نقش مهمان باز کنید. نام سارا را بررسی کنید و ببینید مهمان می‌تواند جلسهٔ معارفه را از مصاحبهٔ کامل تشخیص دهد.

### بررسی نتیجه

صفحهٔ عمومی را از دید مهمان باز کنید. نام نمایشی و منطقهٔ زمانی را می‌توانید در تنظیمات اصلاح کنید.

> **نکتهٔ کاربردی**
>
> اگر مهمان‌ها نام دیگری می‌بینند، نشانی رزرو را مثل مهمان باز کنید و نام نمایشی را در تنظیمات نمایه بررسی کنید.

### رابط‌ها و ابزارهای این کار

- [`POST /v1/host`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=post+%2Fv1%2Fhost)
- [`GET /v1/public/pages/{username}/event-types/{slug}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fpages%2F%7Busername%7D%2Fevent-types%2F%7Bslug%7D)
- [`vaght.get_booking_page`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_booking_page)
- [`vaght.list_my_event_types`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.list_my_event_types)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/host-profile) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-availability"></a>

## ساعت‌های کاری

<p align="center"><img src="../figures/guide-availability.svg" alt="ساعت‌های کاری" width="496"></p>

میزبان پس از ساخت پروفایل رزرو، بخش «زمان‌های آزاد» را باز می‌کند.

### مراحل انجام

1. برنامه و منطقهٔ زمانی آن را انتخاب کنید.
2. بازه‌های هفتگی را وارد کنید، تعطیلات را بررسی کنید و برای تاریخ‌های خاص استثنا بگذارید.

### نمونهٔ عملی

میترا معمولاً سه‌شنبه‌ها از ساعت ۹ تا ۱۲ با داوطلبان جلسه دارد. برای سه‌شنبه‌ای که فقط از ۱۰ تا ۱۱ وقت دارد، استثنای همان تاریخ را ثبت می‌کند.

این سه‌شنبه را با سه‌شنبهٔ بعدی مقایسه کنید. بازهٔ کوتاه باید فقط روی یک تاریخ اثر بگذارد. اگر هنوز ساعتی در دسترس نیست، دلیل آن را ببینید.

### بررسی نتیجه

زمان‌های قابل رزرو را در صفحهٔ عمومی جلسه ببینید. تداخل تقویم یا حداقل مهلت رزرو ممکن است بعضی ساعت‌ها را حذف کند.

> **نکتهٔ کاربردی**
>
> اگر روزی از هفته باز است ولی تاریخ خاصی را نمی‌بینید، استثنای همان تاریخ را بررسی کنید و بعد تقویم و حداقل فاصله تا رزرو را ببینید.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/schedules`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fschedules)
- [`PUT /v1/schedules/{schedule_id}/overrides/{day}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=put+%2Fv1%2Fschedules%2F%7Bschedule_id%7D%2Foverrides%2F%7Bday%7D)
- [`GET /v1/availability/explain`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Favailability%2Fexplain)
- [`vaght.set_day_hours`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=write+vaght.set_day_hours)
- [`vaght.explain_unavailable_time`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.explain_unavailable_time)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/availability) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-event-types"></a>

## قواعد رزرو جلسه

<p align="center"><img src="../figures/guide-event-types.svg" alt="قواعد رزرو جلسه" width="496"></p>

میزبان با یک برنامهٔ کاری فعال به «انواع جلسه ← جلسهٔ جدید» می‌رود.

### مراحل انجام

1. عنوان، آدرس و مدت‌های مجاز را وارد کنید.
2. محل جلسه، مهلت رزرو، فاصلهٔ بین جلسات و سقف روزانه یا هفتگی را تنظیم کنید.
3. سؤال‌های مهمان را مرور کنید.

### نمونهٔ عملی

امیر یک گفت‌وگوی اولیهٔ ۳۰ دقیقه‌ای و یک مصاحبهٔ فنی ۴۵ دقیقه‌ای دارد. پیش و پس از هر جلسه ۱۰ دقیقه فاصله می‌گذارد.

یک ساعت آزاد برای بازهٔ ۵۰ دقیقه‌ای کافی است. مصاحبهٔ فنی ۶۵ دقیقه می‌خواهد، پس پیش از کم‌کردن زمان آماده‌سازی، بازهٔ بلندتری باز کنید.

### بررسی نتیجه

مدت‌ها و ساعت‌های قابل انتخاب را در صفحهٔ عمومی بررسی کنید. هشدار محل جلسه را پیش از ذخیره برطرف کنید.

> **نکتهٔ کاربردی**
>
> اگر جلسهٔ کوتاه جا می‌شود ولی جلسهٔ بلندتر نه، ببینید مدت جلسه و فاصله‌های قبل و بعد در یک بازهٔ کاری جا می‌شوند یا نه.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`GET /v1/public/event-types/{event_type_id}/slots`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fevent-types%2F%7Bevent_type_id%7D%2Fslots)
- [`vaght.get_event_type`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_event_type)
- [`vaght.find_availability`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.find_availability)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/event-types) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-calendar-conflicts"></a>

## بررسی تداخل با گوگل

<p align="center"><img src="../figures/guide-calendar-conflicts.svg" alt="بررسی تداخل با گوگل" width="496"></p>

اگر مدیر اتصال گوگل را در رسانا و وقت فعال کرده باشد، میزبان به «تقویم‌ها ← تقویم گوگل» می‌رود.

### مراحل انجام

1. برای تشخیص تداخل، گزینهٔ زمان‌های پر و خالی را نگه دارید.
2. دسترسی درخواستی را در رسانا مرور و تأیید کنید.
3. پس از بازگشت، وضعیت اتصال را ببینید.

### نمونهٔ عملی

نسرین ساعت ۱۰ در تقویم اصلی گوگلش جلسهٔ تیم دارد. همان تقویم را متصل و بررسی تداخل را فعال می‌کند.

صبح همان روز را در صفحهٔ عمومی رزرو ببینید. اگر ساعت ۱۰ هنوز آزاد است، وضعیت اتصال و تقویمی را که جلسه در آن ثبت شده بررسی کنید.

### بررسی نتیجه

وقت تقویم اصلی را بررسی می‌کند. اگر دسترسی رد یا لغو شده، پیش از تکیه بر تشخیص تداخل دوباره متصل شوید.

> **نکتهٔ کاربردی**
>
> اگر هنوز می‌توان زمان پُر را رزرو کرد، ببینید رویداد در تقویم اصلی گوگل است و اتصال بررسی تداخل برقرار است یا نه.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/calendars`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fcalendars)
- [`GET /v1/calendars/{link_id}/status`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fcalendars%2F%7Blink_id%7D%2Fstatus)
- [`GET /v1/public/event-types/{event_type_id}/slots`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fevent-types%2F%7Bevent_type_id%7D%2Fslots)
- [`vaght.list_calendars`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.list_calendars)
- [`vaght.check_calendar`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.check_calendar)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/calendar-conflicts) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-google-meet"></a>

## ساخت لینک گوگل میت

<p align="center"><img src="../figures/guide-google-meet.svg" alt="ساخت لینک گوگل میت" width="496"></p>

میزبان به اتصال فعال تقویم گوگل با مجوز ثبت رویداد و اجازهٔ استفاده از میت در تیم نیاز دارد.

### مراحل انجام

1. در «تقویم‌ها» مجوز ثبت رویداد را بدهید و تقویم را انتخاب کنید.
2. در «انواع جلسه» گوگل میت را انتخاب و ذخیره کنید.

### نمونهٔ عملی

رامین برای مصاحبهٔ نمونه‌کار گوگل میت می‌خواهد. تقویمش زمان‌های پر را کنار می‌گذارد، پس پیش از انتخاب میت، اجازهٔ ثبت رویداد و تقویم مقصد را بررسی می‌کند.

پس از تأیید رزرو، لینک شرکت‌کننده را در همان رزرو پیدا کنید. اگر ثبت رویداد ناموفق بوده، پیش از وعدهٔ لینک جلسه خطا را برطرف کنید.

### بررسی نتیجه

پس از تأیید رزرو، صفحه به‌صورت خودکار آماده شدن لینک را بررسی می‌کند. اگر ثبت رویداد شکست خورد، میزبان باید دسترسی تقویم را بررسی کند.

> **نکتهٔ کاربردی**
>
> اگر تداخل‌ها مشخص می‌شوند ولی پیوند میت نیست، دسترسی ثبت رویداد و تقویم مقصد را بررسی کنید. مشاهدهٔ وقت‌های آزاد به‌تنهایی برای ثبت رویداد کافی نیست.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/calendars/{link_id}/status`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fcalendars%2F%7Blink_id%7D%2Fstatus)
- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`GET /v1/bookings/{booking_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fbookings%2F%7Bbooking_id%7D)
- [`vaght.check_calendar`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.check_calendar)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_booking)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/google-meet) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-managed-zoom"></a>

## ساخت خودکار جلسهٔ زوم

<p align="center"><img src="../figures/guide-managed-zoom.svg" alt="ساخت خودکار جلسهٔ زوم" width="496"></p>

در «انواع جلسه»، میزبان شخصی به حساب زوم ثبت‌شده در رسانا، سرویس فعال زوم خودکار و مجوز تیم نیاز دارد.

### مراحل انجام

1. «زوم خودکار» را به‌عنوان محل جلسه انتخاب کنید.
2. پیام آمادگی را بخوانید و بدون وارد کردن لینک ذخیره کنید.
3. آدرس رزرو را به مهمان بدهید.

### نمونهٔ عملی

مهناز دو مصاحبهٔ پیاپی دارد. سازمانش زوم مدیریت‌شده را فعال کرده است. او اتصال حساب میزبان خود را بررسی و زوم خودکار را انتخاب می‌کند.

پس از تأیید و آماده‌شدن هر دو رزرو، لینک‌های خصوصی ورود را مقایسه کنید. هر داوطلب باید جلسهٔ جداگانه‌ای داشته باشد.

### بررسی نتیجه

با تأیید رزرو، یک جلسهٔ جداگانه در صف ساخت قرار می‌گیرد. لینک شرکت در جلسه پس از آماده شدن در صفحهٔ خصوصی دیده می‌شود. اگر گزینه فعال نیست، از مدیر بخواهید اتصال حساب میزبان را بررسی کند.

> **نکتهٔ کاربردی**
>
> اگر زوم خودکار برای یک میزبان آماده نیست، پیش از ارائهٔ وقت رزرو از مدیر بخواهید اتصال حساب همان میزبان را در رسانا بررسی کند.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/host/settings`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fhost%2Fsettings)
- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`GET /v1/bookings/{booking_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fbookings%2F%7Bbooking_id%7D)
- [`vaght.get_meeting_settings`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_meeting_settings)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_booking)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/managed-zoom) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-jitsi-meet"></a>

## اتاق جیتسی

<p align="center"><img src="../figures/guide-jitsi-meet.svg" alt="اتاق جیتسی" width="496"></p>

مدیر آدرس امن سرور جیتسی را تنظیم می‌کند و در «تیم ← صفحهٔ رزرو» اجازهٔ استفاده می‌دهد. میزبان وارد «انواع جلسه» می‌شود.

### مراحل انجام

1. جیتسی را انتخاب و آدرس سرور را کنترل کنید.
2. نوع جلسه را ذخیره کنید و از صفحهٔ مهمان یک زمان رزرو کنید.

### نمونهٔ عملی

گروه مصاحبه از سرور جیتسی سازمان استفاده می‌کند. وقتی مهمان گفت‌وگوی سه‌شنبه را به پنجشنبه منتقل می‌کند، شیرین رزرو به‌روزشده را باز می‌کند.

ساعت پنجشنبه را بررسی کنید و با دکمهٔ ورود در رزرو فعلی وارد شوید. نشانی اتاقی را که از تأیید سه‌شنبه برداشته بودید کنار بگذارید.

### بررسی نتیجه

برای هر رزرو تأییدشده یک اتاق خصوصی ساخته می‌شود. پس از جابه‌جایی، اتاق جدید را در صفحهٔ رزرو فعلی پیدا کنید.

> **نکتهٔ کاربردی**
>
> اگر بعد از تغییر ساعت وارد اتاق خالی شدید، رزرو به‌روزشده را باز کنید و از دکمهٔ ورود همان صفحه استفاده کنید.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/public/bookings/{token}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D)
- [`POST /v1/public/bookings/{token}/reschedule`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=post+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D%2Freschedule)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_booking)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/jitsi-meet) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-existing-video-links"></a>

## استفاده از لینک زوم یا تیمز

<p align="center"><img src="../figures/guide-existing-video-links.svg" alt="استفاده از لینک زوم یا تیمز" width="496"></p>

میزبان باید لینک شرکت در جلسهٔ زوم یا مایکروسافت تیمز را داشته باشد و تیم استفاده از آن سرویس را مجاز کرده باشد.

### مراحل انجام

1. در «انواع جلسه» زوم یا تیمز را انتخاب و لینک امن ورود را وارد کنید.
2. اگر آدرس خطا دارد، آن را اصلاح و جلسه را ذخیره کنید.

### نمونهٔ عملی

تیم جذب برای نشست عمومی هفتگی از اتاق ثابت تیمز استفاده می‌کند. نادر برای پیگیری خصوصی، نوع جلسهٔ جدا و لینک شرکت‌کنندهٔ دیگری انتخاب می‌کند.

محل دو جلسهٔ ذخیره‌شده را مقایسه کنید. اگر نشانی یکسان باشد مهمانان وارد یک اتاق می‌شوند. پیش از دعوت، لینک جلسهٔ خصوصی را عوض کنید.

### بررسی نتیجه

همهٔ مهمانان تأییدشدهٔ این نوع جلسه همان لینک را می‌گیرند. برای مصاحبهٔ خصوصی از اتاق انتظار یا نوع جلسهٔ جداگانه استفاده کنید.

> **نکتهٔ کاربردی**
>
> اگر همهٔ رزروها یک اتاق دارند، ببینید نوع جلسه از پیوند ثابت استفاده می‌کند یا نه. برای اتاق‌های جدا، نوع جلسه و پیوند جداگانه بسازید.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/event-types`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fevent-types)
- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`vaght.list_my_event_types`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.list_my_event_types)
- [`vaght.get_event_type`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_event_type)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/existing-video-links) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-private-links"></a>

## دعوت اختصاصی

<p align="center"><img src="../figures/guide-private-links.svg" alt="دعوت اختصاصی" width="496"></p>

میزبان پس از انتشار نوع جلسه به بخش «لینک‌ها» می‌رود.

### مراحل انجام

1. جلسه و پایان مهلت را انتخاب کنید و اگر لازم بود اطلاعات مهمان را از پیش وارد کنید.
2. برای برنامهٔ پذیرا، کد را از همان رویداد بردارید و در فیلد مربوط بگذارید.
3. لینک خصوصی را فقط به دعوت‌شونده بدهید.

### نمونهٔ عملی

یاسمین برای گفت‌وگوی شروع همکاری یک نیروی تازه، لینک یک‌بارمصرف با انقضای جمعه می‌سازد و شناسهٔ همان مورد از برنامهٔ پذیرا را وارد می‌کند.

نوع جلسه، مهلت و شناسه را کنترل کنید. اگر لینک مصرف شده، پیش از ساختن جایگزین ابتدا رزرو تأییدشده را پیدا کنید.

### بررسی نتیجه

مهمان مستقیماً به جلسهٔ موردنظر می‌رسد. اگر لینک یک‌بارمصرف استفاده شده یا مهلتش گذشته است، لینک جدیدی بسازید.

> **نکتهٔ کاربردی**
>
> اگر مهمان نمی‌تواند دوباره از پیوند استفاده کند، زمان انقضا و وضعیت مصرف پیوند را ببینید. فقط برای همان شخص پیوند تازه بسازید.

### رابط‌ها و ابزارهای این کار

- [`POST /v1/scheduling-links`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=post+%2Fv1%2Fscheduling-links)
- [`GET /v1/scheduling-links/{link_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fscheduling-links%2F%7Blink_id%7D)
- [`vaght.create_scheduling_link`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=write+vaght.create_scheduling_link)
- [`vaght.get_scheduling_link`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_scheduling_link)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/private-links) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-host-bookings"></a>

## پیدا کردن جلسه‌ای که میزبان آن هستید

<p align="center"><img src="../figures/guide-host-bookings.svg" alt="پیدا کردن جلسه‌ای که میزبان آن هستید" width="496"></p>

با حساب میزبان وارد شوید و «رزروها» را باز کنید. اگر به هماهنگی رزروهای تیم دسترسی دارید، «رزروهای من» یا «همهٔ تیم» را انتخاب کنید.

### مراحل انجام

1. یکی از بخش‌های «پیش‌رو»، «گذشته» یا «بسته‌شده» را باز کنید.
2. نام مهمان، عنوان رویداد یا شناسه را جست‌وجو کنید.
3. با انتخاب محل برگزاری، وضعیت تداخل تقویم یا حداکثر مدت به دقیقه، فهرست را محدود کنید.
4. نتیجه‌ها را بر اساس زمان شروع یا مدت مرتب کنید و یک رزرو را باز کنید.

### نمونهٔ عملی

میزبان شرکت سیدر ورکس سه رزرو پیش‌رو دارد. برای پیدا کردن جلسهٔ بررسی نمونه‌کار کامرون رید، واژهٔ «Portfolio» را از عنوان انگلیسی رویداد جست‌وجو می‌کند، «حداکثر دقیقه» را روی ۴۵ می‌گذارد و ترتیب «نزدیک‌ترین قرار» را نگه می‌دارد.

ردیف کامرون را باز کنید و ساعت شروع ۹، مدت ۴۵ دقیقه و وضعیت «قطعی» را بررسی کنید. اگر رزرو هنوز قطعی نیست، ببینید منتظر تأیید است یا پرداخت.

### بررسی نتیجه

نام مهمان و میزبان، زمان و وضعیت رزرو را بررسی کنید. «بسته‌شده» شامل رزروهای لغوشده، جابه‌جاشده و منقضی‌شده است. جلسهٔ پیش‌رو ممکن است هنوز در انتظار تأیید یا پرداخت باشد.

> **نکتهٔ کاربردی**
>
> با عوض کردن زبانه، فیلترها باقی می‌مانند. اگر جلسهٔ ۴۵ دقیقه‌ای را پیدا نمی‌کنید، «پاک کردن همه» را بزنید تا محدودیت زمانی کوتاه‌تر برداشته شود. بعد زبانه و محدودهٔ رزروهای تیم را بررسی کنید.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/bookings`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fbookings)
- [`GET /v1/bookings/{booking_id}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fbookings%2F%7Bbooking_id%7D)
- [`vaght.list_team_bookings`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.list_team_bookings)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=read+vaght.get_booking)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/host-bookings) · [همهٔ قابلیت‌ها](features.md)

<a id="topic-guest-changes"></a>

## مدیریت رزرو مهمان

<p align="center"><img src="../figures/guide-guest-changes.svg" alt="مدیریت رزرو مهمان" width="496"></p>

مهمان با لینک خصوصی مدیریت رزرو وارد می‌شود.

### مراحل انجام

1. تاریخ و منطقهٔ زمانی را بررسی کنید.
2. برای جابه‌جایی زمان آزاد دیگری انتخاب کنید یا لغو را تأیید کنید.
3. در رزرو ویدیویی تأییدشده، پس از آماده شدن لینک از دکمهٔ ورود استفاده کنید.

### نمونهٔ عملی

امین دیگر نمی‌تواند در مصاحبهٔ ساعت ۱۱ حاضر شود. لینک خصوصی مدیریت را از تأییدیه باز می‌کند و زمان آزادی در بعدازظهر برمی‌گزیند.

همان رزرو را دوباره باز کنید و ساعت تازه و منطقهٔ زمانی را ببینید. اگر مهلت جابه‌جایی تمام شده، پیش از رزرو دیگری با میزبان تماس بگیرید.

### بررسی نتیجه

صفحهٔ رزرو وضعیت فعلی را نشان می‌دهد. اگر مهلت تغییر گذشته است با میزبان تماس بگیرید. آدرس مدیریت رزرو را محرمانه نگه دارید.

> **نکتهٔ کاربردی**
>
> اگر صفحهٔ عمومی از شما رزرو دوباره می‌خواهد، پیوند مدیریت در تأییدیهٔ اولیه را باز کنید تا همان رزرو را تغییر دهید.

### رابط‌ها و ابزارهای این کار

- [`GET /v1/public/bookings/{token}`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D)
- [`POST /v1/public/bookings/{token}/reschedule`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=api&item=post+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D%2Freschedule)
- [`vaght.reschedule_booking`](../../../apps/web/public/reference/index.html?lang=fa&product=vaght&section=tools&item=outward+vaght.reschedule_booking)

[صفحهٔ تعاملی](../../explore.html?lang=fa#guide/guest-changes) · [همهٔ قابلیت‌ها](features.md)

[معرفی](index.md) · **امکانات** · [دستیار و عامل‌ها](agents.md) · [رابط‌ها](interfaces.md) · [راه‌اندازی](deployment.md)
