"""Personal page addresses ``vaght.resana.ai/{username}`` (spec §3 "آدرس شخصی")."""

import re

from vaght_api.errors import Problem

PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,28})[a-z0-9]$")
MAX_CHANGES_PER_YEAR = 3
REDIRECT_DAYS = 90
LOCK_DAYS = 180

# routes of vaght-web and names of Resana products can never be a person's address
RESERVED = frozenset(
    {
        "app", "api", "b", "l", "t", "p", "me", "ops", "embed", "holidays", "v1", "mcp", "health",
        "healthz", "readyz", "metrics", "static", "assets", "admin", "login", "logout", "auth",
        "www", "docs", "help", "support", "status", "about", "privacy", "terms", "blog",
        "resana", "core", "kadr", "pazira", "moaref", "fori", "ahanroba", "niroo", "tavan",
        "sohbat", "tik", "vaght", "shafaf", "jaryan", "vitrin", "separ", "jooya", "masir",
        "tajrobe", "robots.txt", "sitemap.xml", "favicon.ico", "embed.js",
    }
)  # fmt: skip
# well-known brands and institutions: only operations may hand these out (anti-phishing)
SENSITIVE = frozenset(
    {
        "google", "microsoft", "apple", "telegram", "instagram", "whatsapp", "digikala", "snapp",
        "tapsi", "divar", "aparat", "bale", "eitaa", "rubika", "shaparak", "melli", "mellat",
        "saderat", "parsian", "pasargad", "tejarat", "sepah", "keshavarzi", "maskan", "irancell",
        "mci", "rightel", "zarinpal", "nobitex", "wallex", "government", "police", "court",
        "dadgostari", "mizan", "tax", "maliat", "ssc", "tamin", "bank", "gov",
    }
)  # fmt: skip


def normalize(raw: str) -> str:
    return raw.strip().lower()


def validate(raw: str) -> str:
    """The canonical username, or ``422`` (shape) / ``409 username-unavailable`` (reserved)."""
    name = normalize(raw)
    if not PATTERN.match(name) or "--" in name:
        raise Problem(
            422,
            "validation-error",
            "Invalid username",
            detail="3–30 characters: a–z, 0–9 and hyphens, not at the ends",
        )
    if name in RESERVED:
        raise Problem(409, "username-unavailable", "Username unavailable", detail="reserved")
    return name


def is_sensitive(name: str) -> bool:
    return name in SENSITIVE or any(
        name.startswith(f"{brand}-") or name.endswith(f"-{brand}") for brand in SENSITIVE
    )
