from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictInt, field_validator

from aster_futures_api.account.enums import MarginType
from aster_futures_api.enums import OrderSide, PositionSide
from aster_futures_api.models import AsterResponse, PositiveAmount, Symbol, TimestampMilliseconds


class SignedRequest(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    query: SecretStr = Field(repr=False, exclude=True)
    nonce_microseconds: StrictInt = Field(gt=0)


class AssetBalance(AsterResponse):
    asset: str = Field(min_length=1)
    balance: Decimal
    available_balance: Decimal
    max_withdraw_amount: Decimal | None = None


class Position(AsterResponse):
    symbol: Symbol
    position_side: PositionSide
    position_amount: Decimal = Field(alias="positionAmt")
    entry_price: Decimal
    mark_price: Decimal
    liquidation_price: Decimal
    isolated_margin: Decimal
    leverage: Decimal
    margin_type: MarginType
    unrealized_profit: Decimal = Field(alias="unRealizedProfit")

    @field_validator("margin_type", mode="before")
    @classmethod
    def read_margin_type(cls, value: object) -> object:
        return {"cross": MarginType.CROSSED, "isolated": MarginType.ISOLATED}.get(str(value).lower(), value)

    @property
    def direction(self) -> int:
        if self.position_amount == 0:
            return 0
        if self.position_side is PositionSide.BOTH:
            return 1 if self.position_amount > 0 else -1
        return 1 if self.position_side is PositionSide.LONG else -1


class UserTrade(AsterResponse):
    symbol: Symbol
    trade_id: StrictInt = Field(alias="id", ge=0)
    order_id: StrictInt = Field(gt=0)
    side: OrderSide
    position_side: PositionSide
    price: PositiveAmount
    quantity: PositiveAmount = Field(alias="qty")
    commission: Decimal
    commission_asset: str
    time_milliseconds: TimestampMilliseconds = Field(alias="time")


class CommissionRate(AsterResponse):
    symbol: Symbol
    maker_commission_rate: Decimal
    taker_commission_rate: Decimal


class LeverageBracket(AsterResponse):
    bracket: int
    initial_leverage: int
    notional_cap: Decimal
    notional_floor: Decimal
    maintenance_margin_ratio: Decimal = Field(alias="maintMarginRatio")


class SymbolLeverageBrackets(AsterResponse):
    symbol: Symbol
    brackets: tuple[LeverageBracket, ...]

    @property
    def first_bracket(self) -> LeverageBracket | None:
        return min(self.brackets, key=lambda bracket: bracket.notional_floor, default=None)


class LeverageChange(AsterResponse):
    symbol: Symbol
    leverage: StrictInt = Field(gt=0)
