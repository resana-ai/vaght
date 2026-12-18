"""What a person does in Vaght's pages, for the assistant: one line, one tool (``registry.py``).

``COVERED`` and ``NO_TOOL`` name the other routes; ``tests/unit/test_agent_actions.py`` compares the
three lists with the API, and docs/agent-actions.md is printed from here by
``python -m vaght_api.mcp.actions``.
"""

from vaght_api.mcp import Authority
from vaght_api.mcp.registry import Action, table
from vaght_api.security import ASSISTANT_SCOPES

READ, WRITE, OUTWARD, CRITICAL = Authority
# Vaght's rule (spec §3): no tool returns a guest's contact, a form answer or an address that is a key
HIDDEN = frozenset(
    {"phone", "email", "answers", "manage_url", "webcal_url", "payment_url", "token"}
)

EVENTS_R, EVENTS_W = "vaght.event_types:read", "vaght.event_types:write"
HOURS_R, HOURS_W = "vaght.schedules:read", "vaght.schedules:write"
BOOK_R, BOOK_W = "vaght.bookings:read", "vaght.bookings:write"
LINKS, CALENDARS, TEAM = "vaght.links:write", "vaght.calendars:write", "vaght.teams:write"
REPORTS = "vaght.reports:read"

BOOKING = "/app/bookings/{booking_id}"
TYPES, TYPE = "/app/event-types", "/app/event-types/{event_type_id}"
HOURS, POOLS, CALENDAR = "/app/availability", "/app/team/pools", "/app/calendars"

ACTIONS = (
    # meetings, as their host or coordinator
    Action("get_booking", READ, BOOK_R, "GET /bookings/{booking_id}", BOOKING, "Read one meeting: time, place, guest name, state and history."),
    Action("list_team_bookings", READ, BOOK_R, "GET /bookings", "/app/bookings", "List the meetings (bookings) people made with the host or the team, with filters for state, dates and event type.", row="/app/bookings/{id}"),
    Action("get_schedule_overview", READ, BOOK_R, "GET /host/overview", "/app", "See today's meetings, what waits for the host and the next days at a glance."),
    Action("add_booking_for_guest", OUTWARD, BOOK_W, "POST /bookings", BOOKING, "Book a meeting for a guest by hand, as the host. The guest gets a message with the time.", undo="cancel_hosted_booking"),
    Action("reschedule_hosted_booking", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/reschedule", BOOKING, "Move a meeting to a new time, as its host or coordinator. The guest is told.", undo="reschedule_hosted_booking with the earlier time"),
    Action("cancel_hosted_booking", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/cancel", BOOKING, "Cancel a meeting, as its host or coordinator. The guest is told and the time is free again."),
    Action("ask_guest_to_reschedule", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/request-reschedule", BOOKING, "Ask the guest to choose another time for a meeting."),
    Action("reassign_booking", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/reassign", BOOKING, "Give a team meeting to another host (reassign the interviewer). to_host_id is the new host; null lets Vaght choose whoever is free.", undo="reassign_booking back to the earlier host", must=("to_host_id",)),
    Action("approve_booking", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/approve", BOOKING, "Approve a meeting request that waits for the host. The guest is told.", undo="cancel_hosted_booking"),
    Action("reject_booking", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/reject", BOOKING, "Reject a meeting request that waits for the host. The guest is told."),
    Action("mark_no_show", OUTWARD, BOOK_W, "POST /bookings/{booking_id}/no-show", BOOKING, "Record that somebody did not come to a meeting (no-show).", undo="undo_no_show"),
    Action("undo_no_show", WRITE, BOOK_W, "DELETE /bookings/{booking_id}/no-show", BOOKING, "Take back a no-show record of a meeting.", undo="mark_no_show"),
    Action("mark_attended", WRITE, BOOK_W, "POST /bookings/{booking_id}/attended", BOOKING, "Record that a meeting took place and the guest attended.", undo="mark_no_show"),
    Action("get_closure_impact", READ, BOOK_R, "GET /sudden-closures/{closure_id}/impact", "/app/bookings", "See which meetings a sudden public closure (holiday, air pollution) touches."),
    Action("move_meetings_of_closure", OUTWARD, BOOK_W, "POST /sudden-closures/{closure_id}/propose-reschedule", "/app/bookings", "Ask the guests of meetings on a sudden closure day to choose another time."),
    # one-time links and held times
    Action("list_scheduling_links", READ, LINKS, "GET /scheduling-links", "/app/links", "List the one-time booking links for candidates and whether they were used."),
    Action("get_scheduling_link", READ, LINKS, "GET /scheduling-links/{link_id}", "/app/links", "Read one booking link: held times, uses and the times the candidate proposed."),
    Action("send_scheduling_link", OUTWARD, LINKS, "POST /scheduling-links/{link_id}/send", "/app/links", "Send a booking link to its candidate by message or e-mail. to is the phone or e-mail; null uses the one the link was made with.", must=("channel", "to")),
    Action("revoke_scheduling_link", OUTWARD, LINKS, "POST /scheduling-links/{link_id}/revoke", "/app/links", "Revoke a booking link: the candidate can no longer use it and held times are free again."),
    Action("hold_time", WRITE, LINKS, "POST /holds", "/app/links", "Hold a time for a candidate so that nobody else books it.", undo="release_held_time"),
    Action("extend_held_time", WRITE, LINKS, "PATCH /holds/{hold_id}", "/app/links", "Keep a held time longer.", undo="release_held_time"),
    Action("release_held_time", WRITE, LINKS, "DELETE /holds/{hold_id}", "/app/links", "Free a time that was held for a guest.", undo="hold_time"),
    # the booking page and its event types
    Action("get_booking_page", READ, EVENTS_R, "GET /host", "/app/settings", "Read the person's own booking page: address, name, headline, language and time zone."),
    Action("create_booking_page", OUTWARD, EVENTS_W, "POST /host", "/app/onboarding", "Create the person's public booking page with its address and name.", undo="update_booking_page", must=("time_zone",)),
    Action("update_booking_page", OUTWARD, EVENTS_W, "PATCH /host", "/app/settings", "Edit the public booking page: name, headline, time zone, language, or pause it.", undo="update_booking_page with the values in 'before'"),
    Action("change_page_address", CRITICAL, EVENTS_W, "POST /host/username", "/app/settings", "Change the address (username) of the booking page. Links people already have may stop working."),
    Action("list_my_event_types", READ, EVENTS_R, "GET /event-types", TYPES, "List my meeting types (event types) with their durations: the person's own or the team's, hidden and archived ones too.", row="/app/event-types/{id}"),
    Action("get_event_type", READ, EVENTS_R, "GET /event-types/{event_type_id}", TYPE, "Read every setting of a meeting type: durations, places, buffers, limits and questions."),
    Action("list_event_type_templates", READ, EVENTS_R, "GET /event-type-templates", "/app/event-types/new", "List ready templates for a new meeting type, such as a phone screen or an interview."),
    Action("create_event_type", WRITE, EVENTS_W, "POST /event-types", TYPES, "Create a meeting type (event type). It starts hidden; publish_event_type shows it to guests.", undo="archive_event_type", fixed=(("status", "hidden"),)),
    Action("update_event_type", OUTWARD, EVENTS_W, "PATCH /event-types/{event_type_id}", TYPE, "Edit a meeting type: title, durations, place, buffers, limits, questions or hours. Send only what changes.", undo="update_event_type with the values in 'before'", without=("status",)),
    Action("publish_event_type", OUTWARD, EVENTS_W, "PATCH /event-types/{event_type_id}", TYPE, "Publish a meeting type on the booking page, so that guests can book it.", undo="hide_event_type", fixed=(("status", "active"),), only=()),
    Action("hide_event_type", OUTWARD, EVENTS_W, "PATCH /event-types/{event_type_id}", TYPE, "Hide a meeting type from the booking page. Meetings that are booked stay.", undo="publish_event_type", fixed=(("status", "hidden"),), only=()),
    Action("archive_event_type", OUTWARD, EVENTS_W, "PATCH /event-types/{event_type_id}", TYPE, "Archive a meeting type that is no longer used.", undo="hide_event_type or publish_event_type", fixed=(("status", "archived"),), only=()),
    Action("duplicate_event_type", WRITE, EVENTS_W, "POST /event-types/{event_type_id}/duplicate", TYPES, "Copy a meeting type. The copy starts hidden.", undo="archive_event_type"),
    Action("list_embeds", READ, EVENTS_R, "GET /embeds", TYPES, "List the booking widgets (embeds) made for websites."),
    Action("create_embed", OUTWARD, EVENTS_W, "POST /embeds", TYPES, "Create a booking widget (embed) for a website and get its code.", undo="update_embed"),
    Action("update_embed", OUTWARD, EVENTS_W, "PATCH /embeds/{embed_id}", TYPES, "Edit a booking widget: theme, header, or the websites that may show it."),
    # working hours and settings
    Action("list_working_hours", READ, HOURS_R, "GET /schedules", HOURS, "Read the working hours (availability schedules) and the days that differ."),
    Action("create_working_hours", WRITE, HOURS_W, "POST /schedules", HOURS, "Create a set of working hours (availability schedule).", undo="delete_working_hours", must=("time_zone", "rules")),
    Action("update_working_hours", WRITE, HOURS_W, "PATCH /schedules/{schedule_id}", HOURS, "Change working hours: the weekly rules, name, time zone or holidays. New rules replace all earlier ones, so read list_working_hours first.", undo="update_working_hours with the values in 'before'", current="/schedules"),
    Action("delete_working_hours", CRITICAL, HOURS_W, "DELETE /schedules/{schedule_id}", HOURS, "Delete a set of working hours for good."),
    Action("set_day_hours", WRITE, HOURS_W, "PUT /schedules/{schedule_id}/overrides/{day}", HOURS, "Take a day off or set other hours for one date.", undo="clear_day_hours"),
    Action("clear_day_hours", WRITE, HOURS_W, "DELETE /schedules/{schedule_id}/overrides/{day}", HOURS, "Return one date to the normal working hours.", undo="set_day_hours"),
    Action("explain_unavailable_time", READ, "vaght.availability:read", "GET /availability/explain", HOURS, "Explain why a time cannot be booked with the person or their team."),
    Action("find_common_time", READ, "vaght.availability:read", "POST /availability/query", HOURS, "Find a time when several hosts are free together, for a panel or a team interview."),
    Action("get_meeting_settings", READ, HOURS_R, "GET /host/settings", "/app/settings", "Read reminders, daily digest, limits and message channels."),
    Action("update_meeting_settings", WRITE, HOURS_W, "PATCH /host/settings", "/app/settings", "Change reminders, daily digest, limits per day and message channels.", undo="update_meeting_settings with the values in 'before'"),
    Action("list_notices", READ, HOURS_R, "GET /host/notices", "/app", "List notices about the person's calendars and hours that need attention."),
    Action("resolve_notice", WRITE, HOURS_W, "POST /host/notices/{notice_id}/resolve", "/app", "Mark a notice as done."),
    # connected calendars
    Action("list_calendars", READ, CALENDARS, "GET /calendars", CALENDAR, "List the calendars the person connected and whether they work."),
    Action("connect_calendar", CRITICAL, CALENDARS, "POST /calendars", CALENDAR, "Connect a calendar such as Google. The person signs in to it on the page."),
    Action("update_calendar", WRITE, CALENDARS, "PATCH /calendars/{link_id}", CALENDAR, "Change a connected calendar: its label, whether it blocks times, or where new meetings are written.", undo="update_calendar with the earlier values"),
    Action("disconnect_calendar", CRITICAL, CALENDARS, "DELETE /calendars/{link_id}", CALENDAR, "Disconnect a calendar. Its busy times no longer protect the person's hours."),
    Action("check_calendar", READ, CALENDARS, "GET /calendars/{link_id}/status", CALENDAR, "Check whether a connected calendar answers."),
    Action("sync_calendar", WRITE, CALENDARS, "POST /calendars/{link_id}/resync", CALENDAR, "Read a connected calendar again now."),
    # the team
    Action("list_members", READ, EVENTS_R, "GET /org/members", "/app/team/members", "List the company's people, who has a booking page and whose calendar is connected."),
    Action("list_pools", READ, TEAM, "GET /pools", POOLS, "List the groups (pools) of hosts who share meetings."),
    Action("get_pool", READ, TEAM, "GET /pools/{pool_id}", POOLS, "Read one pool: its hosts, weights and limits."),
    Action("create_pool", WRITE, TEAM, "POST /pools", POOLS, "Create a pool of hosts who share meetings.", undo="delete_pool"),
    Action("update_pool", WRITE, TEAM, "PATCH /pools/{pool_id}", POOLS, "Change a pool's name or how meetings are shared.", undo="update_pool with the values in 'before'", without=("coordinator_ids",)),
    Action("delete_pool", CRITICAL, TEAM, "DELETE /pools/{pool_id}", POOLS, "Delete a pool for good."),
    Action("add_pool_member", OUTWARD, TEAM, "POST /pools/{pool_id}/members", POOLS, "Add a host to a pool. Guests can then be given to them.", undo="remove_pool_member"),
    Action("update_pool_member", OUTWARD, TEAM, "PATCH /pools/{pool_id}/members/{host_id}", POOLS, "Change a host's share of meetings in a pool, their limits, or pause them.", undo="update_pool_member with the earlier values"),
    Action("remove_pool_member", OUTWARD, TEAM, "DELETE /pools/{pool_id}/members/{host_id}", POOLS, "Take a host out of a pool.", undo="add_pool_member"),
    Action("get_pool_fairness", READ, REPORTS, "GET /pools/{pool_id}/fairness", POOLS, "See whether meetings are shared fairly between the hosts of a pool."),
    Action("get_team_settings", READ, TEAM, "GET /org/settings", "/app/team/page", "Read the company's booking settings and its public team page."),
    Action("update_team_settings", CRITICAL, TEAM, "PATCH /org/settings", "/app/team/page", "Change the company's booking settings, limits or public team page."),
    Action("list_company_closures", READ, TEAM, "GET /org/closures", "/app/team/page", "List the days the company is closed."),
    Action("add_company_closure", OUTWARD, TEAM, "POST /org/closures", "/app/team/page", "Close the company for booking on some days.", undo="remove_company_closure"),
    Action("remove_company_closure", OUTWARD, TEAM, "DELETE /org/closures/{closure_id}", "/app/team/page", "Open the company for booking again on a closed day.", undo="add_company_closure"),
    # reports
    Action("get_meeting_report", READ, REPORTS, "GET /reports/overview", "/app/reports", "Report how many meetings were booked, moved, cancelled or missed in a period."),
    Action("get_team_report", READ, REPORTS, "GET /reports/team", "/app/reports", "Report the meetings of each person in the team."),
    Action("get_reminder_report", READ, REPORTS, "GET /reports/reminders", "/app/reports", "Report which reminders were sent and whether they helped."),
    Action("export_meetings", CRITICAL, REPORTS, "POST /exports", "/app/reports", "Export the meetings to a file. The person downloads it on the page."),
)  # fmt: skip

# routes behind the seven tools of tools.py
COVERED = {
    "GET /public/event-types/{event_type_id}/slots": "find_availability",
    "GET /public/event-types/{event_type_id}/days": "find_availability",
    "GET /public/pages/{username}": "list_event_types",
    "GET /public/pages/{username}/event-types/{slug}": "list_event_types",
    "GET /public/teams/{org_slug}": "list_event_types",
    "GET /public/teams/{org_slug}/event-types/{slug}": "list_event_types",
    "GET /public/event-types/{event_type_id}": "list_event_types",
    "POST /public/slot-reservations": "create_booking",
    "DELETE /public/slot-reservations/{reservation_id}": "create_booking",
    "POST /public/bookings": "create_booking",
    "POST /public/links/{token}/select": "create_booking",
    "POST /public/bookings/{token}/reschedule": "reschedule_booking",
    "POST /public/bookings/{token}/cancel": "cancel_booking",
    "GET /me/bookings": "list_bookings",
    "GET /public/links/{token}": "find_availability",
    "POST /scheduling-links": "create_scheduling_link",
    "GET /org/team-page": "get_team_settings",
    "PATCH /org/team-page": "update_team_settings",
    "GET /calendars/providers": "connect_calendar",
}
_GUEST = "the guest's private address is a key: they do this on their own booking page"
_STAFF = "Resana staff only: published by a person on /ops"
_FEED = "a private calendar address is a key: it is shown on /app/calendars only"
_DEV = "developer tool of the test calendar"
NO_TOOL = {
    "GET /me": "the page's own start-up call; core.whoami says who the person is",
    "GET /pools/{pool_id}/members/{host_id}/coverage": "a pool manager reviews conflicts during a host's pause in person",
    "GET /public/bookings/{token}": _GUEST,
    "GET /public/bookings/{token}/ics": _GUEST,
    "POST /public/bookings/{token}/confirm-attendance": _GUEST,
    "DELETE /public/bookings/{token}/guest-data": _GUEST,
    "POST /public/links/{token}/preferences": _GUEST,
    "POST /public/otp": "sends a one-time code to the person's phone",
    "POST /public/otp/verify": "a one-time code: only the person types it",
    "GET /public/challenge": "proof of work for visitors without an account",
    "GET /public/embeds/{embed_id}": "read by the widget on a website",
    "POST /public/abuse-reports": "a form for visitors without an account",
    "GET /holidays": "public calendar page; explain_unavailable_time names a holiday",
    "GET /sudden-closures": "public notice; get_schedule_overview shows it to the host",
    "GET /holidays/{year}/{region}.ics": "read by calendar apps",
    "GET /feeds/{secret}.ics": "read by calendar apps with the private address",
    "GET /webhook-event-types": "developer settings",
    "GET /calendar-feeds": _FEED,
    "POST /calendar-feeds": _FEED,
    "DELETE /calendar-feeds/{feed_id}": _FEED,
    "POST /dev/test-calendar/{link_id}/events": _DEV,
    "GET /dev/test-calendar/{link_id}/events": _DEV,
    "DELETE /dev/test-calendar/{link_id}/events/{event_id}": _DEV,
    "GET /partners/pazira/bookings/{booking_id}": "internal address of another product",
    "GET /embeds/{embed_id}/qr": "raw picture: it is downloaded on the page",
    "GET /operations/{operation_id}": "progress of an export, shown on /app/reports",
    "GET /ops/holiday-sets": _STAFF,
    "POST /ops/holiday-sets": _STAFF,
    "GET /ops/holiday-sets/{set_id}/diff": _STAFF,
    "POST /ops/holiday-sets/{set_id}/publish": _STAFF,
    "GET /ops/sudden-closures": _STAFF,
    "POST /ops/sudden-closures": _STAFF,
    "POST /ops/sudden-closures/{closure_id}/publish": _STAFF,
    "POST /ops/sudden-closures/{closure_id}/retract": _STAFF,
    "GET /ops/abuse-reports": _STAFF,
    "POST /ops/abuse-reports/{report_id}/decisions": _STAFF,
    "POST /ops/usernames/{username}/release": _STAFF,
}
# Scopes that no agent has yet: these tools answer "Missing scope" until the user allows the rows in
# reports/access-changes.md; then set ``agent: true`` in product.yaml and take the scope out here.
WAITING = frozenset({CALENDARS, TEAM, REPORTS})

# Open to Resana's own assistant alone (the owner's yes of 24 December 2026): these scopes, and
# these tools of routes that otherwise answer only a person.
OURS: frozenset[str] = ASSISTANT_SCOPES | frozenset(
    {
        "create_booking_page",
        "update_booking_page",
        "reschedule_hosted_booking",
        "cancel_hosted_booking",
        "ask_guest_to_reschedule",
        "reassign_booking",
    }
)

# Not part of that yes, or a route that answers only a person: an agent gets the page and what to
# fill in there, until the owner allows it (a row in reports/access-changes.md).
PERSON: frozenset[str] = frozenset(
    {
        "add_booking_for_guest",
        "approve_booking",
        "reject_booking",
        "mark_no_show",
        "undo_no_show",
        "mark_attended",
        "move_meetings_of_closure",
        "create_embed",
        "update_embed",
        "update_meeting_settings",
        "resolve_notice",
        "update_calendar",
        "sync_calendar",
        "create_pool",
        "update_pool",
        "add_pool_member",
        "update_pool_member",
        "remove_pool_member",
        "add_company_closure",
        "remove_company_closure",
    }
)


def document() -> str:
    from vaght_api.mcp.tools import CATALOG

    classes = {name: authority.value for name, (authority, _) in CATALOG.items()}
    return table("Vaght", ACTIONS, COVERED, NO_TOOL, classes, PERSON, OURS)


if __name__ == "__main__":
    import sys

    sys.stdout.write(document())
