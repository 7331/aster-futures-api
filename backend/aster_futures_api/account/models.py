from decimal import Decimal
from typing import Literal

from pydantic import Field

from aster_futures_api.account.enums import MarginType, PositionMarginType
from aster_futures_api.enums import OrderSide, PositionSide
from aster_futures_api.models import AsterModel


class UserTradesQuery(AsterModel):
    symbol: str
    limit: int
    start_time_milliseconds: int | None = Field(None, alias="startTime")


class MarginTypeBody(AsterModel):
    symbol: str
    margin_type: MarginType


class LeverageBody(AsterModel):
    symbol: str
    leverage: int


class MarginTypeChange(AsterModel):
    code: Literal[200, "200"]
    message: str | None = Field(None, alias="msg")


class LeverageChange(AsterModel):
    symbol: str
    leverage: int
    maximum_notional_value: Decimal | None = Field(None, alias="maxNotionalValue")


class AssetBalance(AsterModel):
    asset: str
    balance: Decimal
    available_balance: Decimal
    max_withdraw_amount: Decimal | None = None


class Position(AsterModel):
    symbol: str
    position_side: PositionSide
    position_amount: Decimal = Field(alias="positionAmt")
    entry_price: Decimal
    mark_price: Decimal
    liquidation_price: Decimal
    isolated_margin: Decimal
    leverage: Decimal
    margin_type: PositionMarginType
    unrealized_profit: Decimal = Field(alias="unRealizedProfit")


class UserTrade(AsterModel):
    symbol: str
    trade_id: int = Field(alias="id")
    order_id: int
    side: OrderSide
    position_side: PositionSide
    price: Decimal
    quantity: Decimal = Field(alias="qty")
    commission: Decimal
    commission_asset: str
    time_milliseconds: int = Field(alias="time")


class CommissionRate(AsterModel):
    symbol: str
    maker_commission_rate: Decimal
    taker_commission_rate: Decimal


class LeverageBracket(AsterModel):
    bracket: int
    initial_leverage: int
    notional_cap: Decimal
    notional_floor: Decimal
    maintenance_margin_ratio: Decimal = Field(alias="maintMarginRatio")


class LeverageBrackets(AsterModel):
    symbol: str
    brackets: list[LeverageBracket]
