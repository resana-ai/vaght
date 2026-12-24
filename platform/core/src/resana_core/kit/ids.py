import base64
import re
import secrets
import uuid

_CROCKFORD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "0123456789ABCDEFGHJKMNPQRSTVWXYZ")

PREFIXES = frozenset(
    {
        "job",
        "pub",
        "cand",
        "app",
        "pipe",
        "stg",
        "crt",
        "kq",
        "scr",
        "int",
        "sc",
        "ofr",
        "note",
        "apv",
        "drf",
        "rr",
        "ref",
        "imp",
        "exp",
        "bulk",
        "trf",
        "view",
        "tpl",
        "evt",
        "dep",
        "loc",
        "act",
        "vote",
        "tag",
        "msg",
        "slot",
        "kit",
        "dup",
        "rej",
        "frm",
        "q",
        "upl",
        "file",
        "site",
        "dsr",
        "otp",
        "clk",
        "wh",
        "fol",
        "mt",
        "ot",
        "sid",
        "prt",
        "hol",
        "intk",
        "run",
        "fact",
        "org",
        "usr",
        "ses",
        "cli",
        "rt",
        "key",
        "inv",
        "sub",
        "pay",
        "grt",
        "ntf",
        "conn",
        "post",
        "cal",
        "mjob",
        "mapp",
        "whs",
        "whd",
        "mupd",  # a messenger bot update kept for its product
        "aud",
        "aic",
        "inb",
        "ver",
        "feed",
        "ocd",
        "ob",
        "doc",
        "dsrr",
        "hov",
        "hof",
        "seq",
        "enr",
        "prf",
        "ctr",
        "cgr",
        "fid",
        "avl",
        # AI layer: steps, tool calls, ledger, memory, autonomy profiles, policy grants, sandboxes
        "stp",
        "tc",
        "led",
        "mem",
        "aup",
        "pgr",
        "sbx",
    }
)

_ID_RE = re.compile(r"^[a-z]{1,5}_[0-9A-HJKMNP-TV-Z]{26}$")


def new_id(prefix: str) -> str:
    if prefix not in PREFIXES:
        raise ValueError(f"unknown id prefix: {prefix}")
    raw = base64.b32encode(uuid.uuid7().bytes).decode().rstrip("=")
    return f"{prefix}_{raw.translate(_CROCKFORD)}"


def is_id(value: str, prefix: str | None = None) -> bool:
    if not _ID_RE.match(value):
        return False
    return prefix is None or value.startswith(f"{prefix}_")


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def short_code(length: int = 6) -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))
