from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal


OptionType = Literal["call", "put"]
Market = Literal["US", "CN"]


@dataclass(frozen=True)
class OptionQuote:
    market: Market
    underlying: str
    valuation_date: date
    expiry: date
    option_type: OptionType
    strike: float
    bid: float
    ask: float
    volume: int | None
    open_interest: int | None
    spot: float
    rate: float
    dividend_yield: float
    implied_volatility: float | None = None
    forward_override: float | None = None

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def maturity(self) -> float:
        return max((self.expiry - self.valuation_date).days / 365.0, 1.0 / 365.0)

    @property
    def forward(self) -> float:
        if self.forward_override is not None:
            return self.forward_override
        return self.spot * pow(2.718281828459045, (self.rate - self.dividend_yield) * self.maturity)

    @property
    def moneyness(self) -> float:
        return self.strike / self.forward

    def to_dict(self) -> dict:
        value = asdict(self)
        value["valuation_date"] = self.valuation_date.isoformat()
        value["expiry"] = self.expiry.isoformat()
        value["mid"] = self.mid
        value["maturity"] = self.maturity
        value["forward"] = self.forward
        value["moneyness"] = self.moneyness
        return value


@dataclass(frozen=True)
class SabrParameters:
    alpha: float
    beta: float
    rho: float
    nu: float
    rmse: float
    success: bool
    iterations: int

    def to_dict(self) -> dict:
        return asdict(self)
