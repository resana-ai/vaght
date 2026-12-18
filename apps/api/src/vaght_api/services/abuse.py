"""Anti-abuse for public routes without a third-party service (spec §3 "ضدسوءاستفاده").

reCAPTCHA is unreliable in Iran, so the challenge is a proof of work the guest's browser solves in
the background: find ``counter`` so that ``sha256(nonce + ":" + counter)`` has ``bits`` leading zero
bits. The challenge is stateless: ``nonce`` is an HMAC-signed timestamp, valid for ten minutes.
It is asked only after suspicious behaviour (a burst from one device), never of a normal guest.
"""

import hashlib
import hmac
import time

from fastapi import Request

from vaght_api.domain.tokens import keyed_hash
from vaght_api.errors import Problem
from vaght_api.settings import get_settings

DEVICE_COOKIE = "vaght_device"
POW_HEADER = "X-Vaght-Pow"
POW_TTL = 600


def device_id(request: Request) -> str:
    """The cookie that identifies a browser, falling back to the client address; CGNAT puts many
    phones behind one IP, so the address alone is never the limit's key (spec §3)."""
    cookie = request.cookies.get(DEVICE_COOKIE) or request.headers.get("x-vaght-device")
    if cookie and 8 <= len(cookie) <= 64:
        return cookie
    forwarded = request.headers.get("x-forwarded-for", "")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def device_hash(request: Request) -> str:
    return keyed_hash(get_settings().secret_bytes, f"device:{device_id(request)}")[:32]


def _sign(value: str) -> str:
    return hmac.new(
        get_settings().secret_bytes, f"pow:{value}".encode(), hashlib.sha256
    ).hexdigest()[:24]


def issue_challenge(device: str) -> dict[str, object]:
    stamp = str(int(time.time()))
    nonce = f"{stamp}.{_sign(stamp + device)}"
    return {
        "nonce": nonce,
        "bits": get_settings().pow_bits,
        "algorithm": "sha256",
        "expires_in": POW_TTL,
    }


def leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        bits += 8 - byte.bit_length()
        break
    return bits


def verify_challenge(header: str | None, device: str) -> bool:
    """``nonce:counter`` from the browser; True when it is fresh, ours and solved."""
    if not header or ":" not in header:
        return False
    nonce, _, counter = header.rpartition(":")
    stamp, _, signature = nonce.partition(".")
    if not stamp.isdigit() or not hmac.compare_digest(signature, _sign(stamp + device)):
        return False
    if time.time() - int(stamp) > POW_TTL:
        return False
    digest = hashlib.sha256(f"{nonce}:{counter}".encode()).digest()
    return leading_zero_bits(digest) >= get_settings().pow_bits


def require_challenge(request: Request, suspicious: bool) -> None:
    """Raise ``428 challenge-required`` when the device is suspicious and has not solved one."""
    if not suspicious or not get_settings().rate_limits:
        return
    if verify_challenge(request.headers.get(POW_HEADER), device_id(request)):
        return
    raise Problem(
        428,
        "challenge-required",
        "Solve the security challenge to continue",
        challenge=issue_challenge(device_id(request)),
    )


def solve(nonce: str, bits: int) -> int:
    """What the browser does (used by tests and the e2e)."""
    counter = 0
    while leading_zero_bits(hashlib.sha256(f"{nonce}:{counter}".encode()).digest()) < bits:
        counter += 1
    return counter
