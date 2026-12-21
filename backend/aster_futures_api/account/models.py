from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, StrictInt, ValidationInfo, field_validator, model_validator

from aster_futures_api.account.enums import AsterMarginType
from aster_futures_api.enums import AsterOrderSide, AsterPositionSide
from aster_futures_api.models import (
    AsterBody,
    AsterPositiveAmount,
    AsterResponse,
    AsterSymbol,
    AsterSymbolQuery,
    AsterSymbolResponse,
    AsterTimestampMilliseconds,
)


class AsterTradesQuery(AsterSymbolQuery):
    limit: StrictInt = Field(gt=0)
    start_time_milliseconds: StrictInt | None = Field(default=None, ge=0, serialization_alias="startTime")


class AsterMarginTypeBody(AsterBody):
    symbol: AsterSymbol
    margin_type: AsterMarginType


class AsterLeverageBody(AsterBody):
    symbol: AsterSymbol
    leverage: StrictInt = Field(gt=0)


class AsterMarginTypeChange(AsterResponse):
    code: Literal[200, "200"]
    message: str | None = Field(default=None, validation_alias="msg")


class AsterAssetBalance(AsterResponse):
    asset: str = Field(min_length=1)
    balance: Decimal
    available_balance: Decimal
    max_withdraw_amount: Decimal | None = None


class AsterPosition(AsterSymbolResponse):
    position_side: AsterPositionSide
    position_amount: Decimal = Field(alias="positionAmt")
    entry_price: Decimal
    mark_price: Decimal
    liquidation_price: Decimal
    isolated_margin: Decimal
    leverage: Decimal
    margin_type: AsterMarginType
    unrealized_profit: Decimal = Field(alias="unRealizedProfit")

    @field_validator("margin_type", mode="before")
    @classmethod
    def read_margin_type(cls, value: object) -> object:
        return {"cross": AsterMarginType.CROSSED, "isolated": AsterMarginType.ISOLATED}.get(str(value).lower(), value)


class AsterUserTrade(AsterSymbolResponse):
    trade_id: StrictInt = Field(alias="id", ge=0)
    order_id: StrictInt = Field(gt=0)
    side: AsterOrderSide
    position_side: AsterPositionSide
    price: AsterPositiveAmount
    quantity: AsterPositiveAmount = Field(alias="qty")
    commission: Decimal
    commission_asset: str
    time_milliseconds: AsterTimestampMilliseconds = Field(alias="time")


class AsterCommissionRate(AsterSymbolResponse):
    maker_commission_rate: Decimal
    taker_commission_rate: Decimal


class AsterLeverageBracket(AsterResponse):
    bracket: int
    initial_leverage: int
    notional_cap: Decimal
    notional_floor: Decimal
    maintenance_margin_ratio: Decimal = Field(alias="maintMarginRatio")


class AsterSymbolLeverageBrackets(AsterResponse):
    symbol: AsterSymbol
    brackets: tuple[AsterLeverageBracket, ...]


class AsterLeverageChange(AsterSymbolResponse):
    leverage: StrictInt = Field(gt=0)

    @model_validator(mode="after")
    def validate_leverage(self, info: ValidationInfo) -> Self:
        if info.context is not None and self.leverage != info.context.leverage:
            raise ValueError("Aster returned a different leverage")
        return self
