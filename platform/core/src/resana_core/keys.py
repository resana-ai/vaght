import asyncio
import base64
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from resana_core.crypto import seal, unseal
from resana_core.kit.ids import new_id
from resana_core.models import SigningKey


def _b64(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _generate() -> tuple[str, dict[str, str]]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    numbers = key.public_key().public_numbers()
    return pem, {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "n": _b64(numbers.n),
        "e": _b64(numbers.e),
    }


@dataclass(slots=True)
class _Loaded:
    kid: str
    private: rsa.RSAPrivateKey
    public: rsa.RSAPublicKey
    active: bool


class KeyRing:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        issuer: str,
        *,
        refresh_seconds: int = 300,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._issuer = issuer.rstrip("/")
        self._refresh = refresh_seconds
        self._keys: dict[str, _Loaded] = {}
        self._jwks: dict[str, Any] = {"keys": []}
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def issuer(self) -> str:
        return self._issuer

    async def ensure(self) -> None:
        async with self._sessionmaker() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('platform-signing-key'))")
            )
            active = await session.scalar(
                select(SigningKey).where(
                    SigningKey.retired_at.is_(None), SigningKey.activated_at.is_not(None)
                )
            )
            if active is None:
                await self._create(session)
        await self.reload()

    async def rotate(self, *, grace: timedelta) -> str:
        async with self._sessionmaker() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('platform-signing-key'))")
            )
            now = datetime.now(UTC)
            for key in (
                await session.scalars(select(SigningKey).where(SigningKey.retired_at.is_(None)))
            ).all():
                key.retired_at = now + grace
            kid = await self._create(session)
        await self.reload()
        return kid

    async def _create(self, session: AsyncSession) -> str:
        pem, jwk = _generate()
        kid = new_id("key")
        now = datetime.now(UTC)
        session.add(
            SigningKey(
                kid=kid,
                private_sealed=seal(pem, purpose="signing-key", context=kid),
                public_jwk={**jwk, "kid": kid},
                created_at=now,
                activated_at=now,
            )
        )
        await session.flush()
        return kid

    async def reload(self) -> None:
        async with self._lock:
            async with self._sessionmaker() as session:
                now = datetime.now(UTC)
                rows = (
                    await session.scalars(
                        select(SigningKey).where(
                            (SigningKey.retired_at.is_(None)) | (SigningKey.retired_at > now)
                        )
                    )
                ).all()
            keys: dict[str, _Loaded] = {}
            newest: SigningKey | None = None
            for row in rows:
                private = serialization.load_pem_private_key(
                    unseal(row.private_sealed, purpose="signing-key", context=row.kid).encode(),
                    password=None,
                )
                if not isinstance(private, rsa.RSAPrivateKey):
                    continue
                keys[row.kid] = _Loaded(row.kid, private, private.public_key(), False)
                if row.retired_at is None and (
                    newest is None or row.created_at > newest.created_at
                ):
                    newest = row
            if newest is not None:
                keys[newest.kid].active = True
            self._keys = keys
            self._jwks = {"keys": [dict(r.public_jwk) for r in rows]}
            self._loaded_at = time.monotonic()

    async def _fresh(self) -> None:
        if time.monotonic() - self._loaded_at > self._refresh or not self._keys:
            await self.reload()

    async def jwks(self) -> dict[str, Any]:
        await self._fresh()
        return self._jwks

    async def sign(self, claims: dict[str, Any], ttl: int, *, typ: str | None = None) -> str:
        """A JWT on the active key; ``typ`` sets the header's type (``resana-hook+jwt`` marks a
        delivery to a product's hook, which is not an access token)."""
        await self._fresh()
        active = next((k for k in self._keys.values() if k.active), None)
        if active is None:
            await self.ensure()
            active = next(k for k in self._keys.values() if k.active)
        now = int(time.time())
        body = {"iss": self._issuer, "iat": now, "nbf": now, "exp": now + ttl, **claims}
        headers = {"kid": active.kid, **({"typ": typ} if typ else {})}
        return jwt.encode(body, active.private, algorithm="RS256", headers=headers)

    async def verify(self, token: str, *, audience: str | None = None) -> dict[str, Any]:
        await self._fresh()
        try:
            kid = str(jwt.get_unverified_header(token).get("kid", ""))
        except jwt.PyJWTError as exc:
            raise jwt.InvalidTokenError("malformed token") from exc
        key = self._keys.get(kid)
        if key is None:
            await self.reload()
            key = self._keys.get(kid)
        if key is None:
            raise jwt.InvalidTokenError("unknown signing key")
        return dict(
            jwt.decode(
                token,
                key.public,
                algorithms=["RS256"],
                audience=audience,
                issuer=self._issuer,
                options={"verify_aud": audience is not None},
                leeway=5,
            )
        )
