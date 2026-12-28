# Vaght · Interfaces

[Introduction](index.md) · [Features](features.md) · [AI agents](agents.md) · **Interfaces** · [Deployment](deployment.md) · [فارسی](../fa/interfaces.md)

Use Vaght for availability, Sohbat for the interview structure and Tavan for assessments. The Core interview guide lists what each connected service can provide.

<p align="center"><img src="../figures/connections.svg" alt="Service handoff and event delivery" width="496"></p>

Use the service base URL and audience-bound token for the target environment. Substitute identifiers from an authorized record. Inspect parameters, request fields and response types in the interactive reference before sending a request.

[Interactive reference](../../../apps/web/public/reference/index.html) · [Connections](../../explore.html?lang=en#connections) · [Filter tools](../../explore.html?lang=en#tools)

## Declared scopes

A dash means the public entry does not assert that flag. Verify effective permissions for the current session.

| Scope | Purpose | Assistant | Staff only |
| --- | --- | --- | --- |
| `vaght.availability:read` | See free times of booking pages | Yes | — |
| `vaght.event_types:read` | See event types and your page | Yes | — |
| `vaght.event_types:write` | Manage your page and event types | Yes | — |
| `vaght.schedules:read` | See working hours and settings | Yes | — |
| `vaght.schedules:write` | Manage working hours and settings | Yes | — |
| `vaght.calendars:write` | Connect calendars and private feeds | — | — |
| `vaght.bookings:read` | See bookings | Yes | — |
| `vaght.agenda:read` | Read the time and status of a linked onboarding meeting | — | — |
| `vaght.bookings:write` | Book, move and cancel meetings | Yes | — |
| `vaght.links:write` | Make one-time links and hold times | Yes | — |
| `vaght.teams:write` | Manage pools, team settings and closures | — | — |
| `vaght.reports:read` | See reports and export bookings | — | — |
| `vaght.ops:write` | Operate Vaght: holidays, sudden closures, abuse (Resana staff only) | — | Yes |

## MCP tools

<p align="center"><img src="../figures/tools.svg" alt="Workflow, tools and verification" width="496"></p>

Each row names a tool and its declared class. Read the tool policy and approval steps before a change.

| Tool | Class | Activation indicated in the reference |
| --- | --- | --- |
| `vaght.change_page_address` | `critical` | No |
| `vaght.connect_calendar` | `critical` | No |
| `vaght.delete_pool` | `critical` | No |
| `vaght.delete_working_hours` | `critical` | No |
| `vaght.disconnect_calendar` | `critical` | No |
| `vaght.export_meetings` | `critical` | No |
| `vaght.update_team_settings` | `critical` | No |
| `vaght.add_booking_for_guest` | `outward` | No |
| `vaght.add_company_closure` | `outward` | No |
| `vaght.add_pool_member` | `outward` | No |
| `vaght.approve_booking` | `outward` | No |
| `vaght.archive_event_type` | `outward` | No |
| `vaght.ask_guest_to_reschedule` | `outward` | No |
| `vaght.cancel_booking` | `outward` | No |
| `vaght.cancel_hosted_booking` | `outward` | No |
| `vaght.create_booking` | `outward` | No |
| `vaght.create_booking_page` | `outward` | No |
| `vaght.create_embed` | `outward` | No |
| `vaght.hide_event_type` | `outward` | No |
| `vaght.mark_no_show` | `outward` | No |
| `vaght.move_meetings_of_closure` | `outward` | No |
| `vaght.publish_event_type` | `outward` | No |
| `vaght.reassign_booking` | `outward` | No |
| `vaght.reject_booking` | `outward` | No |
| `vaght.remove_company_closure` | `outward` | No |
| `vaght.remove_pool_member` | `outward` | No |
| `vaght.reschedule_booking` | `outward` | No |
| `vaght.reschedule_hosted_booking` | `outward` | No |
| `vaght.revoke_scheduling_link` | `outward` | No |
| `vaght.send_scheduling_link` | `outward` | No |
| `vaght.update_booking_page` | `outward` | No |
| `vaght.update_embed` | `outward` | No |
| `vaght.update_event_type` | `outward` | No |
| `vaght.update_pool_member` | `outward` | No |
| `vaght.check_calendar` | `read` | No |
| `vaght.explain_unavailable_time` | `read` | No |
| `vaght.find_availability` | `read` | No |
| `vaght.find_common_time` | `read` | No |
| `vaght.get_booking` | `read` | No |
| `vaght.get_booking_page` | `read` | No |
| `vaght.get_closure_impact` | `read` | No |
| `vaght.get_event_type` | `read` | No |
| `vaght.get_meeting_report` | `read` | No |
| `vaght.get_meeting_settings` | `read` | No |
| `vaght.get_pool` | `read` | No |
| `vaght.get_pool_fairness` | `read` | No |
| `vaght.get_reminder_report` | `read` | No |
| `vaght.get_schedule_overview` | `read` | No |
| `vaght.get_scheduling_link` | `read` | No |
| `vaght.get_team_report` | `read` | No |
| `vaght.get_team_settings` | `read` | No |
| `vaght.list_bookings` | `read` | No |
| `vaght.list_calendars` | `read` | No |
| `vaght.list_company_closures` | `read` | No |
| `vaght.list_embeds` | `read` | No |
| `vaght.list_event_type_templates` | `read` | No |
| `vaght.list_event_types` | `read` | No |
| `vaght.list_members` | `read` | No |
| `vaght.list_my_event_types` | `read` | No |
| `vaght.list_notices` | `read` | No |
| `vaght.list_pools` | `read` | No |
| `vaght.list_scheduling_links` | `read` | No |
| `vaght.list_team_bookings` | `read` | No |
| `vaght.list_working_hours` | `read` | No |
| `vaght.search_records` | `read` | No |
| `vaght.clear_day_hours` | `write` | No |
| `vaght.create_event_type` | `write` | No |
| `vaght.create_pool` | `write` | No |
| `vaght.create_scheduling_link` | `write` | No |
| `vaght.create_working_hours` | `write` | No |
| `vaght.duplicate_event_type` | `write` | No |
| `vaght.extend_held_time` | `write` | No |
| `vaght.hold_time` | `write` | No |
| `vaght.mark_attended` | `write` | No |
| `vaght.release_held_time` | `write` | No |
| `vaght.resolve_notice` | `write` | No |
| `vaght.set_day_hours` | `write` | No |
| `vaght.sync_calendar` | `write` | No |
| `vaght.undo_no_show` | `write` | No |
| `vaght.update_calendar` | `write` | No |
| `vaght.update_meeting_settings` | `write` | No |
| `vaght.update_pool` | `write` | No |
| `vaght.update_working_hours` | `write` | No |

## Events

| Direction | Published contract names |
| --- | --- |
| Publishes | `vaght.booking.created`, `vaght.booking.rescheduled`, `vaght.booking.cancelled`, `vaght.booking.completed`, `vaght.booking.no_show`, `vaght.scheduling_link.expired` |
| Consumes | `core.dsr.requested`, `core.user.deleted`, `core.member.removed`, `core.org.closed`, `core.product.installed`, `core.product.uninstalled`, `core.entitlement.changed`, `core.consent.revoked`, `core.connection.revoked`, `core.connection.failed`, `core.calendar.changed`, `core.message.failed`, `core.approval.decided` |
| Webhooks | — |

Match the event identifier to the receiving record before replaying a delivery. Confirm the connection separately for this installation.

## HTTP operations

| Method | Path | Operation |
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

[Introduction](index.md) · [Features](features.md) · [AI agents](agents.md) · **Interfaces** · [Deployment](deployment.md)
