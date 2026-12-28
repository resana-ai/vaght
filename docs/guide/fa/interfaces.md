# وقت · رابط‌ها

[معرفی](index.md) · [امکانات](features.md) · [دستیار و عامل‌ها](agents.md) · **رابط‌ها** · [راه‌اندازی](deployment.md) · [English](../en/interfaces.md)

زمان‌بندی را به وقت، ساختار مصاحبه را به صحبت و ارزیابی را به توان بسپارید. راهنمای مصاحبه در هسته اطلاعات هر سرویس متصل را جدا نشان می‌دهد.

<p align="center"><img src="../figures/connections.svg" alt="اتصال و تبادل رویداد" width="496"></p>

برای هر درخواست از نشانی سرویس همان محیط و توکن مختص مخاطب آن استفاده کنید. الگوی مسیر را با شناسهٔ پروندهٔ مجاز پر کنید. روش، پارامترها و پاسخ را در مرجع تعاملی بخوانید.

[مرجع تعاملی](../../../apps/web/public/reference/index.html) · [اتصال‌ها](../../explore.html?lang=fa#connections) · [فیلتر ابزارها](../../explore.html?lang=fa#tools)

## دامنه‌های دسترسی

خط تیره یعنی این ویژگی در شرح عمومی آن دامنه ثبت نشده است. مجوز مؤثر را در نشست جاری بررسی کنید.

| دامنه | کاربرد | دستیار | فقط کارکنان |
| --- | --- | --- | --- |
| `vaght.availability:read` | دیدن زمان‌های آزاد صفحه‌های رزرو | بله | — |
| `vaght.event_types:read` | دیدن نوع جلسه‌ها و صفحه‌ی خودت | بله | — |
| `vaght.event_types:write` | مدیریت صفحه و نوع جلسه‌ها | بله | — |
| `vaght.schedules:read` | دیدن ساعات کاری و تنظیمات | بله | — |
| `vaght.schedules:write` | مدیریت ساعات کاری و تنظیمات | بله | — |
| `vaght.calendars:write` | اتصال تقویم‌ها و فید خصوصی | — | — |
| `vaght.bookings:read` | دیدن رزروها | بله | — |
| `vaght.agenda:read` | خواندن زمان و وضعیت جلسهٔ متصل به برنامهٔ ورود | — | — |
| `vaght.bookings:write` | رزرو، جابه‌جایی و لغو جلسه | بله | — |
| `vaght.links:write` | ساخت لینک یک‌بارمصرف و نگه‌داشتن زمان | بله | — |
| `vaght.teams:write` | مدیریت استخرها، تنظیمات تیم و تعطیلی‌ها | — | — |
| `vaght.reports:read` | دیدن گزارش‌ها و خروجی رزروها | — | — |
| `vaght.ops:write` | عملیات وقت: تعطیلات، تعطیلی ناگهانی، تخلف (فقط کارکنان رسانا) | — | بله |

## ابزارهای MCP

<p align="center"><img src="../figures/tools.svg" alt="گردش کار و ابزارها" width="496"></p>

ردیف‌ها کلاس هر ابزار را نشان می‌دهند. برای هر تغییر ابتدا سیاست همان ابزار و مراحل تأیید را بخوانید.

| ابزار | نوع | نیاز به فعال‌سازی در مرجع |
| --- | --- | --- |
| `vaght.change_page_address` | `critical` | خیر |
| `vaght.connect_calendar` | `critical` | خیر |
| `vaght.delete_pool` | `critical` | خیر |
| `vaght.delete_working_hours` | `critical` | خیر |
| `vaght.disconnect_calendar` | `critical` | خیر |
| `vaght.export_meetings` | `critical` | خیر |
| `vaght.update_team_settings` | `critical` | خیر |
| `vaght.add_booking_for_guest` | `outward` | خیر |
| `vaght.add_company_closure` | `outward` | خیر |
| `vaght.add_pool_member` | `outward` | خیر |
| `vaght.approve_booking` | `outward` | خیر |
| `vaght.archive_event_type` | `outward` | خیر |
| `vaght.ask_guest_to_reschedule` | `outward` | خیر |
| `vaght.cancel_booking` | `outward` | خیر |
| `vaght.cancel_hosted_booking` | `outward` | خیر |
| `vaght.create_booking` | `outward` | خیر |
| `vaght.create_booking_page` | `outward` | خیر |
| `vaght.create_embed` | `outward` | خیر |
| `vaght.hide_event_type` | `outward` | خیر |
| `vaght.mark_no_show` | `outward` | خیر |
| `vaght.move_meetings_of_closure` | `outward` | خیر |
| `vaght.publish_event_type` | `outward` | خیر |
| `vaght.reassign_booking` | `outward` | خیر |
| `vaght.reject_booking` | `outward` | خیر |
| `vaght.remove_company_closure` | `outward` | خیر |
| `vaght.remove_pool_member` | `outward` | خیر |
| `vaght.reschedule_booking` | `outward` | خیر |
| `vaght.reschedule_hosted_booking` | `outward` | خیر |
| `vaght.revoke_scheduling_link` | `outward` | خیر |
| `vaght.send_scheduling_link` | `outward` | خیر |
| `vaght.update_booking_page` | `outward` | خیر |
| `vaght.update_embed` | `outward` | خیر |
| `vaght.update_event_type` | `outward` | خیر |
| `vaght.update_pool_member` | `outward` | خیر |
| `vaght.check_calendar` | `read` | خیر |
| `vaght.explain_unavailable_time` | `read` | خیر |
| `vaght.find_availability` | `read` | خیر |
| `vaght.find_common_time` | `read` | خیر |
| `vaght.get_booking` | `read` | خیر |
| `vaght.get_booking_page` | `read` | خیر |
| `vaght.get_closure_impact` | `read` | خیر |
| `vaght.get_event_type` | `read` | خیر |
| `vaght.get_meeting_report` | `read` | خیر |
| `vaght.get_meeting_settings` | `read` | خیر |
| `vaght.get_pool` | `read` | خیر |
| `vaght.get_pool_fairness` | `read` | خیر |
| `vaght.get_reminder_report` | `read` | خیر |
| `vaght.get_schedule_overview` | `read` | خیر |
| `vaght.get_scheduling_link` | `read` | خیر |
| `vaght.get_team_report` | `read` | خیر |
| `vaght.get_team_settings` | `read` | خیر |
| `vaght.list_bookings` | `read` | خیر |
| `vaght.list_calendars` | `read` | خیر |
| `vaght.list_company_closures` | `read` | خیر |
| `vaght.list_embeds` | `read` | خیر |
| `vaght.list_event_type_templates` | `read` | خیر |
| `vaght.list_event_types` | `read` | خیر |
| `vaght.list_members` | `read` | خیر |
| `vaght.list_my_event_types` | `read` | خیر |
| `vaght.list_notices` | `read` | خیر |
| `vaght.list_pools` | `read` | خیر |
| `vaght.list_scheduling_links` | `read` | خیر |
| `vaght.list_team_bookings` | `read` | خیر |
| `vaght.list_working_hours` | `read` | خیر |
| `vaght.search_records` | `read` | خیر |
| `vaght.clear_day_hours` | `write` | خیر |
| `vaght.create_event_type` | `write` | خیر |
| `vaght.create_pool` | `write` | خیر |
| `vaght.create_scheduling_link` | `write` | خیر |
| `vaght.create_working_hours` | `write` | خیر |
| `vaght.duplicate_event_type` | `write` | خیر |
| `vaght.extend_held_time` | `write` | خیر |
| `vaght.hold_time` | `write` | خیر |
| `vaght.mark_attended` | `write` | خیر |
| `vaght.release_held_time` | `write` | خیر |
| `vaght.resolve_notice` | `write` | خیر |
| `vaght.set_day_hours` | `write` | خیر |
| `vaght.sync_calendar` | `write` | خیر |
| `vaght.undo_no_show` | `write` | خیر |
| `vaght.update_calendar` | `write` | خیر |
| `vaght.update_meeting_settings` | `write` | خیر |
| `vaght.update_pool` | `write` | خیر |
| `vaght.update_working_hours` | `write` | خیر |

## رویدادها

| مسیر | نام‌های ثبت‌شده |
| --- | --- |
| انتشار | `vaght.booking.created`, `vaght.booking.rescheduled`, `vaght.booking.cancelled`, `vaght.booking.completed`, `vaght.booking.no_show`, `vaght.scheduling_link.expired` |
| مصرف | `core.dsr.requested`, `core.user.deleted`, `core.member.removed`, `core.org.closed`, `core.product.installed`, `core.product.uninstalled`, `core.entitlement.changed`, `core.consent.revoked`, `core.connection.revoked`, `core.connection.failed`, `core.calendar.changed`, `core.message.failed`, `core.approval.decided` |
| وب‌هوک | — |

پیش از تکرار تحویل، شناسهٔ رویداد و وضعیت مقصد را با هم ببینید. مشخصات یک رویداد به معنای وجود اتصال فعال در محیط شما نیست.

## عملیات HTTP

| روش | مسیر | عنوان در قرارداد |
| --- | --- | --- |
| `GET` | `/v1/availability/explain` | Why is this time not offered? (the host's view, with codes) |
| `POST` | `/v1/availability/query` | Common free time of several people (coordinators) |
| `GET` | `/v1/bookings` | Bookings the caller may see (guest contact only where allowed) |
| `POST` | `/v1/bookings` | Enter a booking by hand (a phone arrangement) |
| `GET` | `/v1/bookings/{booking_id}` | One booking and its history |
| `POST` | `/v1/bookings/{booking_id}/attended` | «Did the guest come?» - yes |
| `POST` | `/v1/bookings/{booking_id}/cancel` | Host Cancel |
| `DELETE` | `/v1/bookings/{booking_id}/no-show` | Undo a no-show within 48 hours |
| `POST` | `/v1/bookings/{booking_id}/no-show` | Mark a no-show (from 5 minutes after the start until 48 hours after the end) |
| `POST` | `/v1/bookings/{booking_id}/reassign` | Give a member's place to another member of the pool |
| `POST` | `/v1/bookings/{booking_id}/request-reschedule` | Ask the guest to pick a new time |
| `POST` | `/v1/bookings/{booking_id}/reschedule` | Host Reschedule |
| `GET` | `/v1/calendar-feeds` | List Feeds |
| `POST` | `/v1/calendar-feeds` | Create a private ICS URL (shown once; revoke to replace) |
| `DELETE` | `/v1/calendar-feeds/{feed_id}` | Revoke Feed |
| `GET` | `/v1/calendars` | List Calendars |
| `POST` | `/v1/calendars` | Connect a calendar (the person's own, never another member's) |
| `GET` | `/v1/calendars/providers` | What can be connected, and what each connection may see (plain language) |
| `DELETE` | `/v1/calendars/{link_id}` | Disconnect |
| `PATCH` | `/v1/calendars/{link_id}` | Patch Calendar |
| `POST` | `/v1/calendars/{link_id}/resync` | Verify pending personal consent and refresh calendar availability |
| `GET` | `/v1/calendars/{link_id}/status` | Last sync, how fresh the busy cache is, errors: never an event |
| `GET` | `/v1/embeds` | List Embeds |
| `POST` | `/v1/embeds` | Create Embed |
| `PATCH` | `/v1/embeds/{embed_id}` | Patch Embed |
| `GET` | `/v1/embeds/{embed_id}/qr` | QR code of the page or the event type (svg or png) |
| `GET` | `/v1/event-type-templates` | Templates |
| `GET` | `/v1/event-types` | My event types or the team's |
| `POST` | `/v1/event-types` | Create Event Type |
| `GET` | `/v1/event-types/{event_type_id}` | One event type, with a live preview of the next free times |
| `PATCH` | `/v1/event-types/{event_type_id}` | Patch Event Type |
| `POST` | `/v1/event-types/{event_type_id}/duplicate` | Duplicate Event Type |
| `POST` | `/v1/exports` | Export bookings as CSV or JSON (an asynchronous operation) |
| `GET` | `/v1/feeds/{secret}.ics` | A host's private ICS feed (bookings only) |
| `POST` | `/v1/holds` | Create Hold |
| `DELETE` | `/v1/holds/{hold_id}` | Release Hold |
| `PATCH` | `/v1/holds/{hold_id}` | Extend a hold (never beyond 72 hours from its creation) |
| `GET` | `/v1/holidays` | Official and sudden holidays of a region and Jalali year |
| `GET` | `/v1/holidays/{year}/{region}.ics` | ICS feed of a region's holidays |
| `GET` | `/v1/host` | The caller's host profile (404 until onboarding) |
| `PATCH` | `/v1/host` | Patch Host |
| `POST` | `/v1/host` | Create the caller's booking page (onboarding) |
| `GET` | `/v1/host/notices` | Alerts: conflicts, a calendar that stopped, closures |
| `POST` | `/v1/host/notices/{notice_id}/resolve` | Resolve Notice |
| `GET` | `/v1/host/overview` | Today, this week and what needs attention |
| `GET` | `/v1/host/settings` | Get Settings |
| `PATCH` | `/v1/host/settings` | Patch Settings |
| `POST` | `/v1/host/username` | Change the address: 3 times a year, the old one redirects for 90 days |
| `GET` | `/v1/me` | The calling user in the active organisation |
| `GET` | `/v1/me/bookings` | Every booking of the signed-in guest, at every host |
| `GET` | `/v1/operations/{operation_id}` | Get Operation |
| `GET` | `/v1/ops/abuse-reports` | List Abuse |
| `POST` | `/v1/ops/abuse-reports/{report_id}/decisions` | Hide the page, suspend the host or dismiss the report |
| `GET` | `/v1/ops/holiday-sets` | List Holiday Sets |
| `POST` | `/v1/ops/holiday-sets` | Enter the official holidays of a year (a draft) |
| `GET` | `/v1/ops/holiday-sets/{set_id}/diff` | What publishing this version would change |
| `POST` | `/v1/ops/holiday-sets/{set_id}/publish` | The second person publishes |
| `GET` | `/v1/ops/sudden-closures` | List Closures |
| `POST` | `/v1/ops/sudden-closures` | Record a sudden closure from an official notice (a draft) |
| `POST` | `/v1/ops/sudden-closures/{closure_id}/publish` | Second person approves: the days close within a minute, no booking is cancelled |
| `POST` | `/v1/ops/sudden-closures/{closure_id}/retract` | The notice was wrong: the days open again |
| `POST` | `/v1/ops/usernames/{username}/release` | Hand out a brand-like address after checking who asks |
| `GET` | `/v1/org/closures` | List Org Closures |
| `POST` | `/v1/org/closures` | Company days off: they close team event types (and members' hours) |
| `DELETE` | `/v1/org/closures/{closure_id}` | Delete Org Closure |
| `GET` | `/v1/org/members` | Members of the organisation and whether their calendars are ready (no events) |
| `GET` | `/v1/org/settings` | Get Org Settings |
| `PATCH` | `/v1/org/settings` | Patch Org Settings |
| `GET` | `/v1/org/team-page` | Get Team Page |
| `PATCH` | `/v1/org/team-page` | Patch Team Page |
| `GET` | `/v1/partners/pazira/bookings/{booking_id}` | Pazira Meeting |
| `GET` | `/v1/pools` | List Pools |
| `POST` | `/v1/pools` | Create Pool |
| `DELETE` | `/v1/pools/{pool_id}` | Delete Pool |
| `GET` | `/v1/pools/{pool_id}` | Get Pool |
| `PATCH` | `/v1/pools/{pool_id}` | Patch Pool |
| `GET` | `/v1/pools/{pool_id}/fairness` | Bookings per member against their weight, last 30 days |
| `POST` | `/v1/pools/{pool_id}/members` | Add a member; one without a calendar is flagged «no busy data» and needs an admin's approval |
| `DELETE` | `/v1/pools/{pool_id}/members/{host_id}` | Remove Member |
| `PATCH` | `/v1/pools/{pool_id}/members/{host_id}` | Weight, priority, caps, a pause (leave) or approval |
| `GET` | `/v1/pools/{pool_id}/members/{host_id}/coverage` | Coverage |
| `POST` | `/v1/public/abuse-reports` | Report Abuse |
| `POST` | `/v1/public/bookings` | Book a time (Idempotency-Key supported) |
| `GET` | `/v1/public/bookings/{token}` | The guest's own booking page |
| `POST` | `/v1/public/bookings/{token}/cancel` | Cancel |
| `POST` | `/v1/public/bookings/{token}/confirm-attendance` | Confirm Attendance |
| `DELETE` | `/v1/public/bookings/{token}/guest-data` | Delete the guest's data (the booking stays for the host as «deleted guest») |
| `GET` | `/v1/public/bookings/{token}/ics` | Booking Ics |
| `POST` | `/v1/public/bookings/{token}/reschedule` | Reschedule |
| `GET` | `/v1/public/challenge` | A proof-of-work challenge (asked only after suspicious behaviour) |
| `GET` | `/v1/public/embeds/{embed_id}` | What an embed shows (host page or one event type) and where it may be shown |
| `GET` | `/v1/public/event-types/{event_type_id}` | Event Type |
| `GET` | `/v1/public/event-types/{event_type_id}/days` | Days of a month with free times |
| `GET` | `/v1/public/event-types/{event_type_id}/slots` | Free times in the guest's zone and calendar |
| `GET` | `/v1/public/links/{token}` | The candidate's page of a one-time link |
| `POST` | `/v1/public/links/{token}/preferences` | None of these fits: up to three preferred windows |
| `POST` | `/v1/public/links/{token}/select` | Pick a held or panel time: it becomes the booking |
| `POST` | `/v1/public/otp` | Send a code to the guest's phone |
| `POST` | `/v1/public/otp/verify` | Check the code; the answer is the token a booking asks for |
| `GET` | `/v1/public/pages/{username}` | A host's page and its active event types |
| `GET` | `/v1/public/pages/{username}/event-types/{slug}` | Page Event Type |
| `POST` | `/v1/public/slot-reservations` | Hold a time while the form is filled in |
| `DELETE` | `/v1/public/slot-reservations/{reservation_id}` | Release |
| `GET` | `/v1/public/teams/{org_slug}` | A team's page |
| `GET` | `/v1/public/teams/{org_slug}/event-types/{slug}` | Team Event Type |
| `GET` | `/v1/reports/overview` | Bookings, cancellations, no-shows, lead time and conversion |
| `GET` | `/v1/reports/reminders` | Reminders Report |
| `GET` | `/v1/reports/team` | Load per member, fairness, caps and the busy hours |
| `GET` | `/v1/schedules` | List Schedules |
| `POST` | `/v1/schedules` | Create Schedule |
| `DELETE` | `/v1/schedules/{schedule_id}` | Delete Schedule |
| `PATCH` | `/v1/schedules/{schedule_id}` | Patch Schedule |
| `DELETE` | `/v1/schedules/{schedule_id}/overrides/{day}` | Delete Override |
| `PUT` | `/v1/schedules/{schedule_id}/overrides/{day}` | One date: closed, extra hours or only these hours |
| `GET` | `/v1/scheduling-links` | List Links |
| `POST` | `/v1/scheduling-links` | A one-time link for a candidate (Idempotency-Key supported) |
| `GET` | `/v1/scheduling-links/{link_id}` | A link, its holds and the candidate's preferred windows |
| `POST` | `/v1/scheduling-links/{link_id}/revoke` | Revoke Link |
| `POST` | `/v1/scheduling-links/{link_id}/send` | Send the link to the candidate (at most 3 times) |
| `GET` | `/v1/sudden-closures` | Sudden Closures |
| `GET` | `/v1/sudden-closures/{closure_id}/impact` | Which of my (or my team's) bookings a sudden closure touches |
| `POST` | `/v1/sudden-closures/{closure_id}/propose-reschedule` | Offer the guests of the affected bookings three new times |
| `GET` | `/v1/webhook-event-types` | The events Vaght can deliver through Core integrations |

[معرفی](index.md) · [امکانات](features.md) · [دستیار و عامل‌ها](agents.md) · **رابط‌ها** · [راه‌اندازی](deployment.md)
