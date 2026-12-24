from dataclasses import dataclass

import httpx


class PaymentError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class PaymentRequest:
    authority: str
    redirect_url: str


@dataclass(frozen=True, slots=True)
class PaymentVerification:
    ok: bool
    reference_id: str | None
    card_mask: str | None
    code: int
    message: str


class Zarinpal:
    def __init__(self, http: httpx.AsyncClient, merchant_id: str, *, sandbox: bool) -> None:
        self._http = http
        self._merchant = merchant_id
        host = "sandbox.zarinpal.com" if sandbox else "payment.zarinpal.com"
        self.origin = f"https://{host}"
        self._api = f"https://{host}/pg/v4/payment"
        self._start = f"https://{host}/pg/StartPay"

    def pay_url(self, authority: str) -> str:
        return f"{self._start}/{authority}"

    async def request(
        self,
        *,
        amount_irr: int,
        description: str,
        callback_url: str,
        email: str | None,
        mobile: str | None,
    ) -> PaymentRequest:
        metadata = {k: v for k, v in (("email", email), ("mobile", mobile)) if v}
        try:
            res = await self._http.post(
                f"{self._api}/request.json",
                json={
                    "merchant_id": self._merchant,
                    "amount": amount_irr,
                    "currency": "IRR",
                    "description": description,
                    "callback_url": callback_url,
                    "metadata": metadata,
                },
                timeout=20,
            )
        except httpx.HTTPError as exc:
            raise PaymentError(f"gateway unreachable: {exc}") from exc
        body = res.json()
        data = body.get("data") or {}
        if int(data.get("code", 0)) != 100:
            raise PaymentError(str(body.get("errors") or data.get("message") or res.status_code))
        authority = str(data["authority"])
        return PaymentRequest(authority, f"{self._start}/{authority}")

    async def verify(self, *, amount_irr: int, authority: str) -> PaymentVerification:
        try:
            res = await self._http.post(
                f"{self._api}/verify.json",
                json={"merchant_id": self._merchant, "amount": amount_irr, "authority": authority},
                timeout=20,
            )
        except httpx.HTTPError as exc:
            raise PaymentError(f"gateway unreachable: {exc}") from exc
        body = res.json()
        data = body.get("data") or {}
        code = int(data.get("code", 0) or (body.get("errors") or {}).get("code", 0) or 0)
        return PaymentVerification(
            ok=code in (100, 101),
            reference_id=str(data["ref_id"]) if data.get("ref_id") else None,
            card_mask=data.get("card_pan"),
            code=code,
            message=str(data.get("message") or body.get("errors") or ""),
        )
