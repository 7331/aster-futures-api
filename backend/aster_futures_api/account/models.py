from decimal import Decimal
from typing import Literal

from pydantic import Field, PositiveInt, StrictInt

from aster_futures_api.account.enums import MarginType
from aster_futures_api.enums import OrderSide, PositionSide
from aster_futures_api.models import Parameters, Response, Symbol


class TradesQuery(Parameters):
    limit: PositiveInt
    start_time_milliseconds: int | None = Field(None, ge=0, serialization_alias="startTime")


class MarginTypeBody(Parameters):
    margin_type: MarginType


class LeverageBody(Parameters):
    leverage: PositiveInt


class MarginTypeChange(Response):
    code: Literal[200, "200"]
    message: str | None = Field(None, validation_alias="msg")


class LeverageChange(Response):
    symbol: Symbol
    leverage: StrictInt = Field(gt=0)
    maximum_notional_value: Decimal | None = Field(None, validation_alias="maxNotionalValue")


class AssetBalance(Response):
    asset: str = Field(min_length=1)
    balance: Decimal
    available_balance: Decimal
    max_withdraw_amount: Decimal | None = None


class Position(Response):
    symbol: Symbol
    position_side: PositionSide
    position_amount: Decimal = Field(validation_alias="positionAmt")
    entry_price: Decimal
    mark_price: Decimal
    liquidation_price: Decimal
    isolated_margin: Decimal
    leverage: Decimal
    margin_type: Literal["cross", "isolated"]
    unrealized_profit: Decimal = Field(validation_alias="unRealizedProfit")


class UserTrade(Response):
    symbol: Symbol
    trade_id: StrictInt = Field(validation_alias="id", ge=0)
    order_id: StrictInt = Field(gt=0)
    side: OrderSide
    position_side: PositionSide
    price: Decimal = Field(gt=0)
    quantity: Decimal = Field(validation_alias="qty", gt=0)
    commission: Decimal
    commission_asset: str
    time_milliseconds: StrictInt = Field(validation_alias="time", gt=0)


class CommissionRate(Response):
    symbol: Symbol
    maker_commission_rate: Decimal
    taker_commission_rate: Decimal


class LeverageBracket(Response):
    bracket: int
    initial_leverage: int
    notional_cap: Decimal
    notional_floor: Decimal
    maintenance_margin_ratio: Decimal = Field(validation_alias="maintMarginRatio")


class LeverageBrackets(Response):
    symbol: Symbol
    brackets: tuple[LeverageBracket, ...]
