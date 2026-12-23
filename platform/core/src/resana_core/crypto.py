import base64
import hashlib
import hmac
import os
import secrets
import time
from functools import lru_cache

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from resana_core.settings import get_settings


class CryptoError(Exception):
    pass


@lru_cache(maxsize=16)
def subkey(purpose: str) -> bytes:
    master = get_settings().secret_key.get_secret_value().encode()
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=b"resana-core", info=purpose.encode()
    ).derive(master)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def seal(plaintext: str, *, purpose: str = "vault", context: str = "") -> str:
    nonce = os.urandom(12)
    sealed = AESGCM(subkey(purpose)).encrypt(nonce, plaintext.encode(), context.encode())
    return "v1." + _b64(nonce + sealed)


def unseal(token: str, *, purpose: str = "vault", context: str = "") -> str:
    if not token.startswith("v1."):
        raise CryptoError("unknown sealed format")
    raw = _unb64(token[3:])
    try:
        return AESGCM(subkey(purpose)).decrypt(raw[:12], raw[12:], context.encode()).decode()
    except Exception as exc:
        raise CryptoError("sealed value could not be opened") from exc


def mac(message: str, *, purpose: str) -> str:
    return _b64(hmac.new(subkey(purpose), message.encode(), hashlib.sha256).digest())


def mac_ok(message: str, signature: str, *, purpose: str) -> bool:
    return hmac.compare_digest(mac(message, purpose=purpose), signature)


def sign_url_params(resource: str, ttl_seconds: int, *, purpose: str) -> dict[str, str]:
    expires = str(int(time.time()) + ttl_seconds)
    return {"exp": expires, "sig": mac(f"{resource}:{expires}", purpose=purpose)}


def verify_url_params(resource: str, exp: str, sig: str, *, purpose: str) -> bool:
    if not exp.isdigit() or int(exp) < time.time():
        return False
    return mac_ok(f"{resource}:{exp}", sig, purpose=purpose)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def contact_hash(value: str) -> str:
    return mac(value.strip().lower(), purpose="contact-hash")


def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def numeric_code(digits: int = 6) -> str:
    return f"{secrets.randbelow(10**digits):0{digits}d}"
