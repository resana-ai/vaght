"""Keyed hashing and field encryption for personal data at rest.

- ``contact_key`` — HMAC-SHA256 of a normalised phone/email with a per-tenant key: finds
  duplicates without storing or exposing the raw value (e.g. "already referred" checks).
- ``FieldCipher`` — AES-256-GCM for fields that must be readable later by authorised people only
  (bank IBAN, national id, a candidate's contact before consent). Keys come from Vault via settings.
"""

import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = b"v1"


def derive_key(secret: bytes, *context: str) -> bytes:
    """Derive a 32-byte sub-key (e.g. per tenant) from the service secret with HMAC-SHA256."""
    return hmac.new(secret, "\x1f".join(context).encode(), hashlib.sha256).digest()


def contact_key(secret: bytes, tenant_id: str, value: str) -> str:
    """Deterministic, tenant-scoped key for a normalised contact value."""
    key = derive_key(secret, "contact", tenant_id)
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


class FieldCipher:
    """AES-256-GCM with a random nonce; the tenant id is bound as associated data."""

    def __init__(self, secret: bytes) -> None:
        self._secret = secret

    def _aead(self, tenant_id: str) -> AESGCM:
        return AESGCM(derive_key(self._secret, "field", tenant_id))

    def encrypt(self, tenant_id: str, plaintext: str) -> str:
        nonce = os.urandom(12)
        sealed = self._aead(tenant_id).encrypt(nonce, plaintext.encode(), tenant_id.encode())
        return base64.urlsafe_b64encode(_VERSION + nonce + sealed).decode()

    def decrypt(self, tenant_id: str, token: str) -> str:
        raw = base64.urlsafe_b64decode(token.encode())
        if raw[:2] != _VERSION:
            raise ValueError("unknown ciphertext version")
        nonce, sealed = raw[2:14], raw[14:]
        return self._aead(tenant_id).decrypt(nonce, sealed, tenant_id.encode()).decode()


def token_hash(token: str) -> str:
    """Store only the hash of bearer-like links (candidate status pages, signing links)."""
    return hashlib.sha256(token.encode()).hexdigest()
