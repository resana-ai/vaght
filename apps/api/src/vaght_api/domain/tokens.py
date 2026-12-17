"""Opaque tokens for guest links: management links ``/b/{token}``, one-time links ``/l/{token}`` and
calendar feeds ``/v1/feeds/{secret}.ics``. 128 bits of randomness, stored only as a SHA-256 hash,
so a database read never yields a working link (spec §10.8).
"""

import hashlib
import hmac
import secrets
import string

ALPHABET = string.ascii_letters + string.digits
LENGTH = 22  # 62**22 ≈ 2**131


def new_token(length: int = LENGTH) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def keyed_hash(secret: bytes, value: str) -> str:
    return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()


def numeric_code(digits: int = 5) -> str:
    return f"{secrets.randbelow(10**digits):0{digits}d}"
