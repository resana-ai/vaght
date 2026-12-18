"""Fictional people for the in-process Core stand-in (tests, standalone dev runs)."""

from vaght_api.platform.models import Entitlements, OrgMember

ORG = "org_01DEMO000000000000000000"
OTHER_ORG = "org_01OTHER00000000000000000"
NEGAR = "usr_01NEGAR0000000000000000"  # owner, host with a personal page
SAMAN = "usr_01SAMAN0000000000000000"  # recruiter and coordinator
LEILA = "usr_01LEILA0000000000000000"  # interviewer (member)
KAVEH = "usr_01KAVEH0000000000000000"  # interviewer (member), Berlin
VIEWER = "usr_01VIEWER000000000000000"

NAMES = {
    NEGAR: "نگار احمدی",
    SAMAN: "سامان کریمی",
    LEILA: "لیلا رضایی",
    KAVEH: "کاوه نوری",
    VIEWER: "مهمان تماشاگر",
}
ROLES: dict[str, dict[str, str]] = {
    ORG: {
        NEGAR: "owner",
        SAMAN: "recruiter",
        LEILA: "interviewer",
        KAVEH: "interviewer",
        VIEWER: "viewer",
    }
}
# relation → roles that hold it (Core's OpenFGA model: higher roles include lower ones)
INCLUDES = {
    "owner": {"owner"},
    "admin": {"owner", "admin"},
    "recruiter": {"owner", "admin", "recruiter"},
    "hiring_manager": {"owner", "admin", "hiring_manager"},
    "interviewer": {"owner", "admin", "recruiter", "hiring_manager", "interviewer"},
    "employee": {"owner", "admin", "recruiter", "hiring_manager", "interviewer", "employee"},
    "viewer": {"viewer"},
    "member": {"owner", "admin", "recruiter", "hiring_manager", "interviewer", "employee"},
}
ENTITLEMENTS = {
    ORG: Entitlements(
        plan="vaght-team",
        limits={"event_types": -1, "calendars": -1, "sms_monthly": 200, "pools": 50},
        features=["round_robin", "panel", "links", "mcp", "api", "reports_full", "embed_unbranded"],
    )
}
MEMBERS = {
    ORG: [OrgMember(user_id=u, name=NAMES[u], role=r) for u, r in ROLES[ORG].items()],
}
