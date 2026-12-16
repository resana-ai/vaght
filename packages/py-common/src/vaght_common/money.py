"""Money on the wire: integer Rials, ``{"amount": 150000000, "currency": "IRR"}`` (README §7)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Money(BaseModel):
    model_config = ConfigDict(frozen=True)

    amount: int = Field(ge=0, description="Whole Rials")
    currency: Literal["IRR"] = "IRR"

    @classmethod
    def from_toman(cls, toman: int) -> Money:
        return cls(amount=toman * 10)

    @property
    def toman(self) -> int:
        return self.amount // 10
