"""Generate config/keycloak/realm-resana.json (run: python3 scripts/gen_realm.py).

Every person and company here is fictional; the password is a development value only.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_SIGN_IN = "Resana-Demo-2026!"
CORE_URLS = ["http://core.localhost:8080", "http://localhost:8080"]

PEOPLE = [
    ("negar", "Negar", "Ahmadi", "نگار احمدی", "Head of People"),
    ("sara", "Sara", "Mohammadi", "سارا محمدی", "Recruiter"),
    ("bahram", "Bahram", "Karimi", "بهرام کریمی", "Engineering manager"),
    ("ali", "Ali", "Jafari", "علی جعفری", "Software engineer"),
    ("mehdi", "Mehdi", "Sadeghi", "مهدی صادقی", "CEO"),
    ("javad", "Javad", "Rahimi", "جواد رحیمی", "IT"),
    ("leila", "Leila", "Amini", "لیلا امینی", "Legal counsel"),
    ("hamid", "Hamid", "Rostami", "حمید رستمی", "Branch manager"),
]


def person(username: str, first: str, last: str, name_fa: str, title: str) -> dict:
    return {
        "username": f"{username}@diginow.example",
        "email": f"{username}@diginow.example",
        "emailVerified": True,
        "enabled": True,
        "firstName": first,
        "lastName": last,
        "attributes": {"locale": ["fa"], "name_fa": [name_fa], "title": [title]},
        "credentials": [{"type": "password", "value": DEMO_SIGN_IN, "temporary": False}],
    }


realm = {
    "realm": "resana",
    "displayName": "Resana",
    "displayNameHtml": "Resana · رسانا",
    "enabled": True,
    "sslRequired": "external",
    "registrationAllowed": True,
    "registrationEmailAsUsername": True,
    "loginWithEmailAllowed": True,
    "duplicateEmailsAllowed": False,
    "resetPasswordAllowed": True,
    "rememberMe": True,
    "verifyEmail": False,
    "editUsernameAllowed": False,
    "bruteForceProtected": True,
    "permanentLockout": False,
    "failureFactor": 10,
    "maxFailureWaitSeconds": 900,
    "internationalizationEnabled": True,
    "supportedLocales": ["fa", "en"],
    "defaultLocale": "fa",
    "loginTheme": "resana",
    "organizationsEnabled": True,
    "passwordPolicy": "length(10) and notUsername and notEmail",
    "accessTokenLifespan": 300,
    "ssoSessionIdleTimeout": 28800,
    "ssoSessionMaxLifespan": 86400,
    "otpPolicyType": "totp",
    "otpPolicyAlgorithm": "HmacSHA1",
    "otpPolicyDigits": 6,
    "otpPolicyPeriod": 30,
    "webAuthnPolicyPasswordlessRpEntityName": "Resana",
    "webAuthnPolicyPasswordlessUserVerificationRequirement": "required",
    "webAuthnPolicyPasswordlessRequireResidentKey": "Yes",
    "webAuthnPolicyPasswordlessPasskeysEnabled": True,
    "smtpServer": {
        "host": "mailpit",
        "port": "1025",
        "from": "sso@resana.local",
        "fromDisplayName": "Resana SSO",
    },
    "clients": [
        {
            "clientId": "resana-core",
            "name": "Resana Core",
            "description": "Sign in with Resana: Core brokers every product's login to this realm.",
            "enabled": True,
            "protocol": "openid-connect",
            "publicClient": False,
            "clientAuthenticatorType": "client-secret",
            "secret": "resana-core-sso-dev-secret",
            "standardFlowEnabled": True,
            "implicitFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": True,
            "redirectUris": [f"{u}/sso/callback" for u in CORE_URLS],
            "webOrigins": ["+"],
            "rootUrl": CORE_URLS[0],
            "attributes": {
                "pkce.code.challenge.method": "S256",
                "post.logout.redirect.uris": "##".join(f"{u}/*" for u in CORE_URLS),
                "frontchannel.logout.session.required": "true",
            },
            "defaultClientScopes": ["web-origins", "acr", "profile", "roles", "basic", "email"],
            "optionalClientScopes": ["offline_access", "organization"],
        }
    ],
    "users": [person(*p) for p in PEOPLE]
    + [
        {
            "username": "service-account-resana-core",
            "enabled": True,
            "serviceAccountClientId": "resana-core",
            "clientRoles": {
                "realm-management": ["view-users", "query-users", "view-realm", "manage-users"]
            },
        }
    ],
    "organizations": [
        {
            "name": "DigiNow",
            "alias": "diginow",
            "enabled": True,
            "description": "دیجی‌نو — a fictional Tehran e-commerce company used by every demo.",
            "domains": [{"name": "diginow.example", "verified": True}],
            "members": [
                {"username": f"{p[0]}@diginow.example", "membershipType": "UNMANAGED"}
                for p in PEOPLE
            ],
        }
    ],
}

out = ROOT / "config" / "keycloak" / "realm-resana.json"
out.write_text(json.dumps(realm, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"wrote {out.relative_to(ROOT)}")
