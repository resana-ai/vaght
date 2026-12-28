# What the assistant can do in Vaght

Printed by `python -m vaght_api.mcp.actions`; do not edit it here. A test compares
it with the routes of the API: a new action without a tool or a reason fails.

- `read` looks. `write` changes only the person's own account or company and can be undone.
- `outward`: another person sees it, or it books or sends. It waits until the person agrees.
- `critical`: the tool does nothing. It answers with the page and what to fill in there.
- `(person)`: the route answers only a person. An agent gets the page, as for `critical`.
- `(own)`: only Resana's own assistant may do it; an outside app cannot.

| Action of the API | Tool | Class | Page |
|---|---|---|---|
| `GET /public/embeds/{embed_id}` | none: read by the widget on a website | | |
| `GET /public/pages/{username}` | `list_event_types` | read | |
| `GET /public/pages/{username}/event-types/{slug}` | `list_event_types` | read | |
| `GET /public/teams/{org_slug}` | `list_event_types` | read | |
| `GET /public/teams/{org_slug}/event-types/{slug}` | `list_event_types` | read | |
| `GET /public/event-types/{event_type_id}` | `list_event_types` | read | |
| `GET /public/event-types/{event_type_id}/days` | `find_availability` | read | |
| `GET /public/event-types/{event_type_id}/slots` | `find_availability` | read | |
| `POST /public/slot-reservations` | `create_booking` | outward | |
| `DELETE /public/slot-reservations/{reservation_id}` | `create_booking` | outward | |
| `POST /public/otp` | none: sends a one-time code to the person's phone | | |
| `POST /public/otp/verify` | none: a one-time code: only the person types it | | |
| `POST /public/bookings` | `create_booking` | outward | |
| `GET /public/bookings/{token}` | none: the guest's private address is a key: they do this on their own booking page | | |
| `POST /public/bookings/{token}/reschedule` | `reschedule_booking` | outward | |
| `POST /public/bookings/{token}/cancel` | `cancel_booking` | outward | |
| `POST /public/bookings/{token}/confirm-attendance` | none: the guest's private address is a key: they do this on their own booking page | | |
| `DELETE /public/bookings/{token}/guest-data` | none: the guest's private address is a key: they do this on their own booking page | | |
| `GET /public/bookings/{token}/ics` | none: the guest's private address is a key: they do this on their own booking page | | |
| `GET /public/links/{token}` | `find_availability` | read | |
| `POST /public/links/{token}/select` | `create_booking` | outward | |
| `POST /public/links/{token}/preferences` | none: the guest's private address is a key: they do this on their own booking page | | |
| `GET /public/challenge` | none: proof of work for visitors without an account | | |
| `POST /public/abuse-reports` | none: a form for visitors without an account | | |
| `GET /me/bookings` | `list_bookings` | read | |
| `GET /holidays` | none: public calendar page; explain_unavailable_time names a holiday | | |
| `GET /sudden-closures` | none: public notice; get_schedule_overview shows it to the host | | |
| `GET /holidays/{year}/{region}.ics` | none: read by calendar apps | | |
| `GET /feeds/{secret}.ics` | none: read by calendar apps with the private address | | |
| `GET /webhook-event-types` | none: developer settings | | |
| `GET /me` | none: the page's own start-up call; core.whoami says who the person is | | |
| `POST /host` | `create_booking_page` | outward (own) | `/app/onboarding` |
| `GET /host` | `get_booking_page` | read | `/app/settings` |
| `PATCH /host` | `update_booking_page` | outward (own) | `/app/settings` |
| `POST /host/username` | `change_page_address` | critical (own) | `/app/settings` |
| `GET /host/settings` | `get_meeting_settings` | read (own) | `/app/settings` |
| `PATCH /host/settings` | `update_meeting_settings` | write (person) | `/app/settings` |
| `GET /host/notices` | `list_notices` | read (own) | `/app` |
| `POST /host/notices/{notice_id}/resolve` | `resolve_notice` | write (person) | `/app` |
| `GET /host/overview` | `get_schedule_overview` | read | `/app` |
| `GET /event-type-templates` | `list_event_type_templates` | read | `/app/event-types/new` |
| `GET /event-types` | `list_my_event_types` | read | `/app/event-types` |
| `POST /event-types` | `create_event_type` | write (own) | `/app/event-types` |
| `GET /event-types/{event_type_id}` | `get_event_type` | read | `/app/event-types/{event_type_id}` |
| `PATCH /event-types/{event_type_id}` | `update_event_type` | outward (own) | `/app/event-types/{event_type_id}` |
| `PATCH /event-types/{event_type_id}` | `publish_event_type` | outward (own) | `/app/event-types/{event_type_id}` |
| `PATCH /event-types/{event_type_id}` | `hide_event_type` | outward (own) | `/app/event-types/{event_type_id}` |
| `PATCH /event-types/{event_type_id}` | `archive_event_type` | outward (own) | `/app/event-types/{event_type_id}` |
| `POST /event-types/{event_type_id}/duplicate` | `duplicate_event_type` | write (own) | `/app/event-types` |
| `GET /schedules` | `list_working_hours` | read (own) | `/app/availability` |
| `POST /schedules` | `create_working_hours` | write (own) | `/app/availability` |
| `PATCH /schedules/{schedule_id}` | `update_working_hours` | write (own) | `/app/availability` |
| `DELETE /schedules/{schedule_id}` | `delete_working_hours` | critical (own) | `/app/availability` |
| `PUT /schedules/{schedule_id}/overrides/{day}` | `set_day_hours` | write (own) | `/app/availability` |
| `DELETE /schedules/{schedule_id}/overrides/{day}` | `clear_day_hours` | write (own) | `/app/availability` |
| `GET /availability/explain` | `explain_unavailable_time` | read | `/app/availability` |
| `POST /availability/query` | `find_common_time` | read | `/app/availability` |
| `GET /org/members` | `list_members` | read | `/app/team/members` |
| `GET /calendars/providers` | `connect_calendar` | critical | |
| `GET /calendars` | `list_calendars` | read | `/app/calendars` |
| `POST /calendars` | `connect_calendar` | critical | `/app/calendars` |
| `PATCH /calendars/{link_id}` | `update_calendar` | write (person) | `/app/calendars` |
| `DELETE /calendars/{link_id}` | `disconnect_calendar` | critical | `/app/calendars` |
| `GET /calendars/{link_id}/status` | `check_calendar` | read | `/app/calendars` |
| `POST /calendars/{link_id}/resync` | `sync_calendar` | write (person) | `/app/calendars` |
| `GET /calendar-feeds` | none: a private calendar address is a key: it is shown on /app/calendars only | | |
| `POST /calendar-feeds` | none: a private calendar address is a key: it is shown on /app/calendars only | | |
| `DELETE /calendar-feeds/{feed_id}` | none: a private calendar address is a key: it is shown on /app/calendars only | | |
| `POST /dev/test-calendar/{link_id}/events` | none: developer tool of the test calendar | | |
| `GET /dev/test-calendar/{link_id}/events` | none: developer tool of the test calendar | | |
| `DELETE /dev/test-calendar/{link_id}/events/{event_id}` | none: developer tool of the test calendar | | |
| `GET /partners/pazira/bookings/{booking_id}` | none: internal address of another product | | |
| `GET /bookings` | `list_team_bookings` | read | `/app/bookings` |
| `GET /bookings/{booking_id}` | `get_booking` | read | `/app/bookings/{booking_id}` |
| `POST /bookings` | `add_booking_for_guest` | outward (person) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/reschedule` | `reschedule_hosted_booking` | outward (own) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/cancel` | `cancel_hosted_booking` | outward (own) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/no-show` | `mark_no_show` | outward (person) | `/app/bookings/{booking_id}` |
| `DELETE /bookings/{booking_id}/no-show` | `undo_no_show` | write (person) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/attended` | `mark_attended` | write (person) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/request-reschedule` | `ask_guest_to_reschedule` | outward (own) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/reassign` | `reassign_booking` | outward (own) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/approve` | `approve_booking` | outward (person) | `/app/bookings/{booking_id}` |
| `POST /bookings/{booking_id}/reject` | `reject_booking` | outward (person) | `/app/bookings/{booking_id}` |
| `POST /holds` | `hold_time` | write | `/app/links` |
| `PATCH /holds/{hold_id}` | `extend_held_time` | write | `/app/links` |
| `DELETE /holds/{hold_id}` | `release_held_time` | write | `/app/links` |
| `POST /scheduling-links` | `create_scheduling_link` | write | |
| `GET /scheduling-links` | `list_scheduling_links` | read | `/app/links` |
| `GET /scheduling-links/{link_id}` | `get_scheduling_link` | read | `/app/links` |
| `POST /scheduling-links/{link_id}/send` | `send_scheduling_link` | outward | `/app/links` |
| `POST /scheduling-links/{link_id}/revoke` | `revoke_scheduling_link` | outward | `/app/links` |
| `GET /pools` | `list_pools` | read | `/app/team/pools` |
| `POST /pools` | `create_pool` | write (person) | `/app/team/pools` |
| `GET /pools/{pool_id}` | `get_pool` | read | `/app/team/pools` |
| `PATCH /pools/{pool_id}` | `update_pool` | write (person) | `/app/team/pools` |
| `DELETE /pools/{pool_id}` | `delete_pool` | critical | `/app/team/pools` |
| `POST /pools/{pool_id}/members` | `add_pool_member` | outward (person) | `/app/team/pools` |
| `PATCH /pools/{pool_id}/members/{host_id}` | `update_pool_member` | outward (person) | `/app/team/pools` |
| `GET /pools/{pool_id}/members/{host_id}/coverage` | none: a pool manager reviews conflicts during a host's pause in person | | |
| `DELETE /pools/{pool_id}/members/{host_id}` | `remove_pool_member` | outward (person) | `/app/team/pools` |
| `GET /pools/{pool_id}/fairness` | `get_pool_fairness` | read | `/app/team/pools` |
| `GET /org/settings` | `get_team_settings` | read | `/app/team/page` |
| `PATCH /org/settings` | `update_team_settings` | critical | `/app/team/page` |
| `GET /org/team-page` | `get_team_settings` | read | |
| `PATCH /org/team-page` | `update_team_settings` | critical | |
| `GET /org/closures` | `list_company_closures` | read | `/app/team/page` |
| `POST /org/closures` | `add_company_closure` | outward (person) | `/app/team/page` |
| `DELETE /org/closures/{closure_id}` | `remove_company_closure` | outward (person) | `/app/team/page` |
| `GET /embeds` | `list_embeds` | read | `/app/event-types` |
| `POST /embeds` | `create_embed` | outward (person) | `/app/event-types` |
| `PATCH /embeds/{embed_id}` | `update_embed` | outward (person) | `/app/event-types` |
| `GET /embeds/{embed_id}/qr` | none: raw picture: it is downloaded on the page | | |
| `GET /reports/overview` | `get_meeting_report` | read | `/app/reports` |
| `GET /reports/team` | `get_team_report` | read | `/app/reports` |
| `GET /reports/reminders` | `get_reminder_report` | read | `/app/reports` |
| `POST /exports` | `export_meetings` | critical | `/app/reports` |
| `GET /operations/{operation_id}` | none: progress of an export, shown on /app/reports | | |
| `GET /sudden-closures/{closure_id}/impact` | `get_closure_impact` | read | `/app/bookings` |
| `POST /sudden-closures/{closure_id}/propose-reschedule` | `move_meetings_of_closure` | outward (person) | `/app/bookings` |
| `GET /ops/holiday-sets` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/holiday-sets` | none: Resana staff only: published by a person on /ops | | |
| `GET /ops/holiday-sets/{set_id}/diff` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/holiday-sets/{set_id}/publish` | none: Resana staff only: published by a person on /ops | | |
| `GET /ops/sudden-closures` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/sudden-closures` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/sudden-closures/{closure_id}/publish` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/sudden-closures/{closure_id}/retract` | none: Resana staff only: published by a person on /ops | | |
| `GET /ops/abuse-reports` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/abuse-reports/{report_id}/decisions` | none: Resana staff only: published by a person on /ops | | |
| `POST /ops/usernames/{username}/release` | none: Resana staff only: published by a person on /ops | | |
