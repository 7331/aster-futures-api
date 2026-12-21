from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictInt, field_validator

from aster_futures_api.account.enums import MarginType
from aster_futures_api.enums import OrderSide, PositionSide
from aster_futures_api.models import (
    AsterBody,
    AsterResponse,
    PositiveAmount,
    Symbol,
    SymbolQuery,
    TimestampMilliseconds,
)

type WalletAddress = Annotated[str, Field(pattern=r"^0x[0-9a-fA-F]{40}$")]


class AsterCredentials(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    user_address: WalletAddress
    agent_address: WalletAddress | None = None
    private_key: SecretStr = Field(repr=False, exclude=True)


class TradesQuery(SymbolQuery):
    limit: StrictInt = Field(gt=0)
    start_time_milliseconds: StrictInt | None = Field(default=None, ge=0, serialization_alias="startTime")

    def require_symbols(self, trades: list[UserTrade]) -> None:
        if any(trade.symbol != self.symbol for trade in trades):
            raise ValueError("Aster returned trades for another symbol")


class MarginTypeBody(AsterBody):
    symbol: Symbol
    margin_type: MarginType


class LeverageBody(AsterBody):
    symbol: Symbol
    leverage: StrictInt = Field(gt=0)


class MarginTypeChange(AsterResponse):
    code: Literal[200, "200"]
    message: str | None = Field(default=None, validation_alias="msg")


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

    @staticmethod
    def require_positions(positions: list[Position], *, query: SymbolQuery | None) -> None:
        if not positions or (query is not None and any(row.symbol != query.symbol for row in positions)):
            raise ValueError("Expected position information for the requested account and symbol")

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

    def require_symbol(self, *, symbol: str) -> None:
        if self.symbol != symbol:
            raise ValueError("Commission rate belongs to another symbol")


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

    def require_leverage(self, *, body: LeverageBody) -> None:
        if self.symbol != body.symbol or self.leverage != body.leverage:
            raise ValueError("Aster did not confirm the requested symbol and leverage")
