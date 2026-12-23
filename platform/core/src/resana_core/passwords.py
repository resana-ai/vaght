from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
_DUMMY = _HASHER.hash("resana-timing-equalizer")

MIN_LENGTH = 10
MAX_LENGTH = 256


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    try:
        return _HASHER.verify(stored or _DUMMY, password) and stored is not None
    except VerifyMismatchError, VerificationError, InvalidHashError:
        return False


def needs_rehash(stored: str) -> bool:
    return _HASHER.check_needs_rehash(stored)


def weakness(password: str, *, email: str, name: str) -> str | None:
    if len(password) < MIN_LENGTH:
        return "too_short"
    if len(password) > MAX_LENGTH:
        return "too_long"
    lowered = password.lower()
    local = email.split("@", 1)[0].lower()
    if len(set(password)) < 4:
        return "too_simple"
    if local and len(local) >= 4 and local in lowered:
        return "contains_email"
    if any(part and len(part) >= 4 and part.lower() in lowered for part in name.split()):
        return "contains_name"
    return None
