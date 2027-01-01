# Vaght · Features

[Introduction](index.md) · **Features** · [AI agents](agents.md) · [Interfaces](interfaces.md) · [Deployment](deployment.md) · [فارسی](../fa/features.md)

Set a 30-minute portfolio review with a ten-minute buffer. Check the time zone as a guest, reserve one slot and verify that rescheduling releases the original time.

<p align="center"><img src="../figures/features.svg" alt="First task, feature index and AI assistant" width="496"></p>

| Guide | Before you start |
| --- | --- |
| [Publish a booking page](features.md#topic-host-profile) | Hosts start in Vaght → Onboarding after signing in to their organization. |
| [Set working hours](features.md#topic-availability) | Hosts use Availability after creating their booking profile. |
| [Set booking rules](features.md#topic-event-types) | Hosts open Event types → New with a working schedule. |
| [Check Google availability](features.md#topic-calendar-conflicts) | Hosts use Calendars → Google Calendar when the administrator has enabled the Google connection in Resana and Vaght. |
| [Create a Google Meet link](features.md#topic-google-meet) | A host needs an active Google Calendar connection with event-writing permission and a team policy allowing Meet. |
| [Create a private Zoom meeting](features.md#topic-managed-zoom) | In Event types, personal hosts need a Zoom account added in Resana, the managed Zoom service enabled and team permission. |
| [Offer a Jitsi room](features.md#topic-jitsi-meet) | The administrator configures the HTTPS Jitsi server and permits Jitsi in Team → Booking page. A host opens Event types. |
| [Use an existing Zoom or Teams link](features.md#topic-existing-video-links) | A host opens Event types with a participant link from Zoom or Microsoft Teams and team permission for that service. |
| [Invite one guest](features.md#topic-private-links) | Hosts open Links after publishing an event type. |
| [Find a meeting you host](features.md#topic-host-bookings) | Sign in as a host and open Bookings. If you can coordinate team bookings, choose Mine or Whole team. |
| [Manage a reservation](features.md#topic-guest-changes) | Guests use the private management link included with their booking. |

![Vaght](../../images/workspace.png)

Vaght associates each booking with a host, availability window and guest. Check the time zone and the calendar connection before sharing a meeting link.

<a id="topic-host-profile"></a>

## Publish a booking page

<p align="center"><img src="../figures/guide-host-profile.svg" alt="Publish a booking page" width="496"></p>

Hosts start in Vaght → Onboarding after signing in to their organization.

### Steps

1. Choose a username, display name, language and time zone.
2. Pick the first meeting type and enter the page address.

### Worked example

Sara sets up a personal page for 20-minute introductions. She enters her professional name, chooses Persian and sets her time zone to Tehran.

Open the address as a guest. Check that the host is Sara and that a guest can distinguish the introductory meeting from a full interview.

### Check the result

Open the public address as a guest. Adjust the profile in Settings if the time zone or displayed name is wrong.

> **Field note**
>
> If guests see the wrong name, open your booking address as a guest and check the display name in profile settings.

### Related API operations and tools

- [`POST /v1/host`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=post+%2Fv1%2Fhost)
- [`GET /v1/public/pages/{username}/event-types/{slug}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fpages%2F%7Busername%7D%2Fevent-types%2F%7Bslug%7D)
- [`vaght.get_booking_page`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_booking_page)
- [`vaght.list_my_event_types`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.list_my_event_types)

[Interactive chapter](../../explore.html?lang=en#guide/host-profile) · [All features](features.md)

<a id="topic-availability"></a>

## Set working hours

<p align="center"><img src="../figures/guide-availability.svg" alt="Set working hours" width="496"></p>

Hosts use Availability after creating their booking profile.

### Steps

1. Select a schedule and its time zone.
2. Enter weekly intervals, review holiday rules and add exceptions for specific dates.

### Worked example

Mitra normally meets candidates on Tuesdays from 9 to 12. On one Tuesday she can only meet from 10 to 11, so she creates a date exception.

Compare this Tuesday with the next one. The shorter interval should apply to just one date. Check the explanation for any remaining missing time.

### Check the result

Check the resulting slots on a public event page. A busy calendar or notice period can remove an otherwise available time.

> **Field note**
>
> If a weekday is open but one date is missing, check the exception for that date, then compare it with your calendar and notice period.

### Related API operations and tools

- [`GET /v1/schedules`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fschedules)
- [`PUT /v1/schedules/{schedule_id}/overrides/{day}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=put+%2Fv1%2Fschedules%2F%7Bschedule_id%7D%2Foverrides%2F%7Bday%7D)
- [`GET /v1/availability/explain`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Favailability%2Fexplain)
- [`vaght.set_day_hours`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=write+vaght.set_day_hours)
- [`vaght.explain_unavailable_time`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.explain_unavailable_time)

[Interactive chapter](../../explore.html?lang=en#guide/availability) · [All features](features.md)

<a id="topic-event-types"></a>

## Set booking rules

<p align="center"><img src="../figures/guide-event-types.svg" alt="Set booking rules" width="496"></p>

Hosts open Event types → New with a working schedule.

### Steps

1. Enter the title, address and durations.
2. Choose a meeting location, notice period, buffers and daily or weekly limits.
3. Review guest questions before saving.

### Worked example

Amir offers a 30-minute screen and a 45-minute technical interview. He reserves 10 minutes before and after each meeting.

A free hour can hold the 50-minute block. The technical interview needs 65 minutes, so offer a longer interval before reducing preparation time.

### Check the result

Use the public page to check available durations and times. Resolve any location warning before saving.

> **Field note**
>
> If a short meeting fits but a longer one doesn’t, check whether the duration and both buffers fit inside a single working interval.

### Related API operations and tools

- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`GET /v1/public/event-types/{event_type_id}/slots`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fevent-types%2F%7Bevent_type_id%7D%2Fslots)
- [`vaght.get_event_type`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_event_type)
- [`vaght.find_availability`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.find_availability)

[Interactive chapter](../../explore.html?lang=en#guide/event-types) · [All features](features.md)

<a id="topic-calendar-conflicts"></a>

## Check Google availability

<p align="center"><img src="../figures/guide-calendar-conflicts.svg" alt="Check Google availability" width="496"></p>

Hosts use Calendars → Google Calendar when the administrator has enabled the Google connection in Resana and Vaght.

### Steps

1. Keep the free/busy option for conflict checks.
2. Review the requested permission in Resana and authorize the calendar.
3. Check the connection status when you return.

### Worked example

Nasrin has a 10 o’clock staff meeting on her primary Google calendar. She connects that calendar and turns on conflict checking.

Look up that morning on the public booking page. If 10 o’clock is still available, inspect the connection status and the calendar containing the event.

### Check the result

Vaght checks the primary calendar. If access was declined or revoked, reconnect before relying on conflict checks.

> **Field note**
>
> If a busy time remains bookable, check whether the event is on your primary Google calendar and whether conflict checking is connected.

### Related API operations and tools

- [`GET /v1/calendars`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fcalendars)
- [`GET /v1/calendars/{link_id}/status`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fcalendars%2F%7Blink_id%7D%2Fstatus)
- [`GET /v1/public/event-types/{event_type_id}/slots`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fevent-types%2F%7Bevent_type_id%7D%2Fslots)
- [`vaght.list_calendars`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.list_calendars)
- [`vaght.check_calendar`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.check_calendar)

[Interactive chapter](../../explore.html?lang=en#guide/calendar-conflicts) · [All features](features.md)

<a id="topic-google-meet"></a>

## Create a Google Meet link

<p align="center"><img src="../figures/guide-google-meet.svg" alt="Create a Google Meet link" width="496"></p>

A host needs an active Google Calendar connection with event-writing permission and a team policy allowing Meet.

### Steps

1. In Calendars, grant event writes and select the calendar as the write target.
2. In Event types, choose Google Meet and save.

### Worked example

Ramin wants Google Meet for portfolio interviews. His calendar already blocks busy periods, so he checks event-writing permission and the destination calendar before selecting Meet.

After a confirmed booking, look for the participant link on that booking. If the calendar write failed, resolve that error before promising a meeting link.

### Check the result

After confirmation the booking page checks for the meeting link. A failed write requires the host to review calendar access.

> **Field note**
>
> If conflicts are detected but a Meet link is missing, check event-writing access and the destination calendar. Free/busy access alone can’t create the event.

### Related API operations and tools

- [`GET /v1/calendars/{link_id}/status`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fcalendars%2F%7Blink_id%7D%2Fstatus)
- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`GET /v1/bookings/{booking_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fbookings%2F%7Bbooking_id%7D)
- [`vaght.check_calendar`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.check_calendar)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_booking)

[Interactive chapter](../../explore.html?lang=en#guide/google-meet) · [All features](features.md)

<a id="topic-managed-zoom"></a>

## Create a private Zoom meeting

<p align="center"><img src="../figures/guide-managed-zoom.svg" alt="Create a private Zoom meeting" width="496"></p>

In Event types, personal hosts need a Zoom account added in Resana, the managed Zoom service enabled and team permission.

### Steps

1. Choose Automatic Zoom as the location.
2. Check the readiness message and save without entering a link.
3. Offer the event to the guest.

### Worked example

Two candidates have back-to-back interviews with Mahnaz. Her organization has enabled managed Zoom, so she checks her mapped host account and selects Automatic Zoom.

When both bookings are confirmed and ready, compare their private join links. Each candidate should have a separate meeting.

### Check the result

Confirmation queues a separate meeting. The private booking shows the participant link when ready. If unavailable, ask the administrator to review the host mapping.

> **Field note**
>
> If Automatic Zoom isn’t ready for one host, ask the administrator to check that host’s account mapping in Resana before offering the booking.

### Related API operations and tools

- [`GET /v1/host/settings`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fhost%2Fsettings)
- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`GET /v1/bookings/{booking_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fbookings%2F%7Bbooking_id%7D)
- [`vaght.get_meeting_settings`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_meeting_settings)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_booking)

[Interactive chapter](../../explore.html?lang=en#guide/managed-zoom) · [All features](features.md)

<a id="topic-jitsi-meet"></a>

## Offer a Jitsi room

<p align="center"><img src="../figures/guide-jitsi-meet.svg" alt="Offer a Jitsi room" width="496"></p>

The administrator configures the HTTPS Jitsi server and permits Jitsi in Team → Booking page. A host opens Event types.

### Steps

1. Select Jitsi Meet and verify the displayed server.
2. Save the event and book a time through the guest page.

### Worked example

A panel uses the organization’s Jitsi server. When the guest moves Tuesday’s conversation to Thursday, Shirin reopens the updated reservation.

Check Thursday’s time and use the join button on the current reservation. Discard the room address copied from Tuesday’s confirmation.

### Check the result

Each confirmed booking gets a private room. After rescheduling, use the current booking link to find the new room.

> **Field note**
>
> If you entered an empty room after a time change, reopen the updated booking and use its current join button.

### Related API operations and tools

- [`GET /v1/public/bookings/{token}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D)
- [`POST /v1/public/bookings/{token}/reschedule`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=post+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D%2Freschedule)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_booking)

[Interactive chapter](../../explore.html?lang=en#guide/jitsi-meet) · [All features](features.md)

<a id="topic-existing-video-links"></a>

## Use an existing Zoom or Teams link

<p align="center"><img src="../figures/guide-existing-video-links.svg" alt="Use an existing Zoom or Teams link" width="496"></p>

A host opens Event types with a participant link from Zoom or Microsoft Teams and team permission for that service.

### Steps

1. Select Zoom or Teams and paste the HTTPS join link.
2. Correct any address warning, then save the event.

### Worked example

The recruiting team uses a fixed Teams room for a weekly open house. For a private follow-up, Nader chooses a separate meeting type and a different participant link.

Compare the two saved locations. If the same URL appears on both, guests would share a room. Change the private event link before inviting them.

### Check the result

Every confirmed guest for that event type receives the same link. Use a waiting room or separate event types for private interviews.

> **Field note**
>
> If every booking gets the same room, check whether the event type uses a fixed link. Use separate event types with distinct links for separate rooms.

### Related API operations and tools

- [`GET /v1/event-types`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fevent-types)
- [`GET /v1/event-types/{event_type_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fevent-types%2F%7Bevent_type_id%7D)
- [`vaght.list_my_event_types`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.list_my_event_types)
- [`vaght.get_event_type`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_event_type)

[Interactive chapter](../../explore.html?lang=en#guide/existing-video-links) · [All features](features.md)

<a id="topic-private-links"></a>

## Invite one guest

<p align="center"><img src="../figures/guide-private-links.svg" alt="Invite one guest" width="496"></p>

Hosts open Links after publishing an event type.

### Steps

1. Select the event, set the expiry and optionally prefill guest details.
2. For a Pazira agenda item, copy its external reference into the matching field.
3. Share the resulting private link only with the invitee.

### Worked example

For one new hire’s onboarding conversation, Yasmin creates a single-use link that expires on Friday and includes the reference from the Pazira agenda item.

Confirm the meeting type, expiry and reference. If the link is already consumed, find the confirmed booking before issuing a replacement.

### Check the result

The invitation brings the guest to the intended event. A consumed single-use link or an expired invitation needs a replacement.

> **Field note**
>
> If an invitee can’t reuse a link, check its expiry and whether it has been consumed. Create a replacement for that person only.

### Related API operations and tools

- [`POST /v1/scheduling-links`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=post+%2Fv1%2Fscheduling-links)
- [`GET /v1/scheduling-links/{link_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fscheduling-links%2F%7Blink_id%7D)
- [`vaght.create_scheduling_link`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=write+vaght.create_scheduling_link)
- [`vaght.get_scheduling_link`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_scheduling_link)

[Interactive chapter](../../explore.html?lang=en#guide/private-links) · [All features](features.md)

<a id="topic-host-bookings"></a>

## Find a meeting you host

<p align="center"><img src="../figures/guide-host-bookings.svg" alt="Find a meeting you host" width="496"></p>

Sign in as a host and open Bookings. If you can coordinate team bookings, choose Mine or Whole team.

### Steps

1. Choose Upcoming, Past or Closed.
2. Search by guest, event or reference.
3. Narrow the list by meeting location, calendar conflict or maximum duration in minutes.
4. Sort by start time or duration and open a booking.

### Worked example

The host at Cedar Works has three upcoming bookings. To find Cameron Reed’s portfolio review, the host searches for Portfolio, sets Max minutes to 45 and keeps Next meeting first.

Open Cameron’s row and verify the 09:00 start, 45-minute duration and Confirmed status. If the status is still pending, check whether approval or payment is outstanding before counting the meeting as confirmed.

### Check the result

Check the guest, host, time and status on the booking. Closed includes cancelled, rescheduled and expired bookings. A future meeting can still be waiting for approval or payment.

> **Field note**
>
> Switching tabs keeps your filters. If a 45-minute meeting disappears, select Clear all to remove any shorter time limit, then check the selected tab and team scope.

### Related API operations and tools

- [`GET /v1/bookings`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fbookings)
- [`GET /v1/bookings/{booking_id}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fbookings%2F%7Bbooking_id%7D)
- [`vaght.list_team_bookings`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.list_team_bookings)
- [`vaght.get_booking`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=read+vaght.get_booking)

[Interactive chapter](../../explore.html?lang=en#guide/host-bookings) · [All features](features.md)

<a id="topic-guest-changes"></a>

## Manage a reservation

<p align="center"><img src="../figures/guide-guest-changes.svg" alt="Manage a reservation" width="496"></p>

Guests use the private management link included with their booking.

### Steps

1. Review the date and time zone.
2. Choose reschedule and select an available slot, or choose cancellation and confirm.
3. For a confirmed video booking, open the join button when ready.

### Worked example

Amin can no longer make his 11 o’clock interview. He opens the private management link from his confirmation and chooses an available afternoon slot.

Reopen the same reservation. Confirm the new time and time zone. If the change window has closed, contact the host before creating another booking.

### Check the result

The current reservation shows its status. If the change window has closed, contact the host. Keep the management address private.

> **Field note**
>
> If the public page asks you to book again, use the management link in your original confirmation to change the existing booking.

### Related API operations and tools

- [`GET /v1/public/bookings/{token}`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=get+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D)
- [`POST /v1/public/bookings/{token}/reschedule`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=api&item=post+%2Fv1%2Fpublic%2Fbookings%2F%7Btoken%7D%2Freschedule)
- [`vaght.reschedule_booking`](../../../apps/web/public/reference/index.html?lang=en&product=vaght&section=tools&item=outward+vaght.reschedule_booking)

[Interactive chapter](../../explore.html?lang=en#guide/guest-changes) · [All features](features.md)

[Introduction](index.md) · **Features** · [AI agents](agents.md) · [Interfaces](interfaces.md) · [Deployment](deployment.md)
