from decimal import Decimal
from enum import IntEnum, StrEnum
import re
from typing import Annotated, Final, Literal, Self, override

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    SecretStr,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)


class AsterApiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None, error_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code

    @override
    def __repr__(self) -> str:
        return f"{type(self).__name__}({str(self)!r}, status_code={self.status_code}, error_code={self.error_code})"


class AsterResponseError(AsterApiError):
    pass


class AsterUnavailableError(AsterApiError):
    pass


class AsterNotExecutedError(AsterApiError):
    pass


class AsterRequestRejectedError(AsterApiError):
    pass


class AsterInputError(AsterApiError):
    pass


class RateLimitKind(StrEnum):
    HOST = "host"
    IP_BAN = "ip_ban"
    ORDERS = "orders"


class AsterRateLimitedError(AsterApiError):
    def __init__(
        self,
        *,
        kind: RateLimitKind,
        retry_after_seconds: float,
        status_code: int | None,
        error_code: int | None,
    ) -> None:
        super().__init__("Aster rate limit in effect", status_code=status_code, error_code=error_code)
        self.kind = kind
        self.retry_after_seconds = retry_after_seconds


class ExchangeCode(IntEnum):
    SUCCESS = 200
    UNKNOWN = -1000
    DISCONNECTED = -1001
    RATE_LIMIT = -1003
    UNEXPECTED_RESPONSE = -1006
    BACKEND_TIMEOUT = -1007
    ORDER_RATE_LIMIT = -1015
    INVALID_SYMBOL = -1121
    ORDER_NOT_FOUND = -2013
    MARGIN_TYPE_ALREADY_SET = -4046
    NONCE_EXPIRED = -4225
    NONCE_WINDOW_PASSED = -4227


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class PositionSide(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"
    BOTH = "BOTH"


class MarginType(StrEnum):
    ISOLATED = "ISOLATED"
    CROSSED = "CROSSED"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_MARKET = "STOP_MARKET"
    TAKE_PROFIT = "TAKE_PROFIT"
    TAKE_PROFIT_MARKET = "TAKE_PROFIT_MARKET"
    TRAILING_STOP_MARKET = "TRAILING_STOP_MARKET"


class TimeInForce(StrEnum):
    GOOD_TILL_CANCEL = "GTC"
    GOOD_TILL_CROSSING = "GTX"
    IMMEDIATE_OR_CANCEL = "IOC"
    FILL_OR_KILL = "FOK"


class WorkingType(StrEnum):
    MARK_PRICE = "MARK_PRICE"
    CONTRACT_PRICE = "CONTRACT_PRICE"


class OrderStatus(StrEnum):
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"

    @property
    def is_final(self) -> bool:
        return self not in {OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED}


class KlineInterval(StrEnum):
    MINUTE = "1m"
    HOUR = "1h"


class AsterModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", allow_inf_nan=False, hide_input_in_errors=True)


class ResponseCode(AsterModel):
    code: StrictInt | Annotated[str, Field(pattern=r"^-?\d{1,10}$")] = ExchangeCode.SUCCESS
    message: str | None = Field(default=None, alias="msg")


class Confirmation(AsterModel):
    code: Literal[200]


class SignedRequest(AsterModel):
    query: SecretStr = Field(repr=False)
    nonce_microseconds: PositiveInt


SYMBOL_PATTERN: Final = re.compile(r"[\w-]+")
CLIENT_ORDER_ID_PATTERN: Final = r"^[.A-Za-z:/0-9_-]{1,36}$"


def normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not SYMBOL_PATTERN.fullmatch(normalized) or not any(character.isalnum() for character in normalized):
        raise AsterInputError("Expected one futures symbol such as BTCUSDT")
    return normalized


type PositiveAmount = Annotated[Decimal, Field(gt=0)]
type NonNegativeAmount = Annotated[Decimal, Field(ge=0)]


class OrderRequest(AsterModel):
    model_config = ConfigDict(extra="forbid")
    symbol: Annotated[str, AfterValidator(normalize_symbol)]
    client_order_id: str = Field(pattern=CLIENT_ORDER_ID_PATTERN, serialization_alias="newClientOrderId")
    side: OrderSide
    position_side: PositionSide = Field(serialization_alias="positionSide")
    quantity: PositiveAmount


class MarketOrderRequest(OrderRequest):
    order_type: Literal[OrderType.MARKET] = Field(default=OrderType.MARKET, serialization_alias="type")


class LimitOrderRequest(OrderRequest):
    order_type: Literal[OrderType.LIMIT] = Field(default=OrderType.LIMIT, serialization_alias="type")
    price: PositiveAmount
    time_in_force: TimeInForce = Field(serialization_alias="timeInForce")


class TrailingStopOrderRequest(OrderRequest):
    order_type: Literal[OrderType.TRAILING_STOP_MARKET] = Field(
        default=OrderType.TRAILING_STOP_MARKET, serialization_alias="type"
    )
    time_in_force: Literal[TimeInForce.GOOD_TILL_CANCEL] = Field(
        default=TimeInForce.GOOD_TILL_CANCEL, serialization_alias="timeInForce"
    )
    activation_price: PositiveAmount | None = Field(default=None, serialization_alias="activationPrice")
    callback_rate_percent: Decimal = Field(ge=Decimal("0.1"), le=5, serialization_alias="callbackRate")
    working_type: WorkingType = Field(serialization_alias="workingType")


class AssetBalance(AsterModel):
    asset: str
    balance: Decimal
    available_balance: Decimal = Field(alias="availableBalance")
    max_withdraw_amount: Decimal | None = Field(default=None, alias="maxWithdrawAmount")


class Position(AsterModel):
    symbol: str
    position_side: PositionSide = Field(alias="positionSide")
    position_amount: Decimal = Field(alias="positionAmt")
    entry_price: Decimal = Field(alias="entryPrice")
    mark_price: Decimal = Field(alias="markPrice")
    liquidation_price: Decimal = Field(alias="liquidationPrice")
    isolated_margin: Decimal = Field(alias="isolatedMargin")
    leverage: Decimal
    margin_type: MarginType = Field(alias="marginType")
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


class OrderIdentity(AsterModel):
    order_id: StrictInt = Field(alias="orderId", gt=0)
    client_order_id: str = Field(alias="clientOrderId", min_length=1)
    symbol: str = Field(min_length=1)
    status: OrderStatus


class OpenOrder(OrderIdentity):
    side: OrderSide
    position_side: PositionSide = Field(alias="positionSide")
    order_type: OrderType = Field(alias="type")
    price: NonNegativeAmount
    original_quantity: NonNegativeAmount = Field(alias="origQty")
    stop_price: NonNegativeAmount = Field(alias="stopPrice")
    close_position: StrictBool = Field(alias="closePosition")


class PlacedOrder(OrderIdentity):
    executed_quantity: NonNegativeAmount = Field(alias="executedQty")
    average_price: NonNegativeAmount = Field(alias="avgPrice")
    order_time_milliseconds: StrictInt | None = Field(default=None, alias="time", gt=0)

    original_quantity: NonNegativeAmount | None = Field(default=None, alias="origQty")
    side: OrderSide | None = None
    position_side: PositionSide | None = Field(default=None, alias="positionSide")

    @model_validator(mode="after")
    def validate_execution(self) -> Self:
        if self.executed_quantity > 0 and self.status in {OrderStatus.NEW, OrderStatus.REJECTED}:
            raise ValueError("An unexecuted order cannot report a fill")
        if self.original_quantity is not None and self.executed_quantity > self.original_quantity:
            raise ValueError("The executed quantity exceeds the order quantity")
        return self

    def require_lookup_time(self, sent_at_milliseconds: int) -> None:
        if self.order_time_milliseconds is None or self.order_time_milliseconds < sent_at_milliseconds:
            raise AsterResponseError("Order time does not identify this submission")

    def require_submission(self, order: OrderRequest, *, sent_at_milliseconds: int) -> None:
        if self.symbol != order.symbol or self.client_order_id != order.client_order_id:
            raise AsterResponseError("Aster acknowledged a different order")
        if self.order_time_milliseconds is not None and self.order_time_milliseconds < sent_at_milliseconds:
            raise AsterResponseError("Aster acknowledged an earlier order")
        if self.side is not None and self.side is not order.side:
            raise AsterResponseError("Aster acknowledged a different side")
        if self.position_side is not None and self.position_side is not order.position_side:
            raise AsterResponseError("Aster acknowledged a different position")
        if self.original_quantity is not None and self.original_quantity != order.quantity:
            raise AsterResponseError("Aster acknowledged a different quantity")
        if self.executed_quantity > order.quantity:
            raise AsterResponseError("Execution exceeds the requested quantity")

    @property
    def is_final(self) -> bool:
        return self.status.is_final

    @property
    def is_resting(self) -> bool:
        return not self.status.is_final

    @property
    def is_filled(self) -> bool:
        return self.status is OrderStatus.FILLED

    @property
    def is_settled(self) -> bool:
        if not self.is_final:
            return False
        if self.executed_quantity == 0:
            return not self.is_filled
        return self.average_price > 0


class UserTrade(AsterModel):
    symbol: str = Field(min_length=1)
    trade_id: int = Field(alias="id")
    order_id: StrictInt = Field(alias="orderId", gt=0)
    side: OrderSide
    position_side: PositionSide = Field(alias="positionSide")
    price: PositiveAmount
    quantity: PositiveAmount = Field(alias="qty")
    commission: Decimal
    commission_asset: str = Field(alias="commissionAsset")
    time_milliseconds: PositiveInt = Field(alias="time")


class CommissionRate(AsterModel):
    symbol: str
    maker_commission_rate: Decimal = Field(alias="makerCommissionRate")
    taker_commission_rate: Decimal = Field(alias="takerCommissionRate")


class LeverageBracket(AsterModel):
    bracket: int
    initial_leverage: int = Field(alias="initialLeverage")
    notional_cap: Decimal = Field(alias="notionalCap")
    notional_floor: Decimal = Field(alias="notionalFloor")
    maintenance_margin_ratio: Decimal = Field(alias="maintMarginRatio")


class SymbolLeverageBrackets(AsterModel):
    symbol: str
    brackets: tuple[LeverageBracket, ...]

    @property
    def first_bracket(self) -> LeverageBracket | None:
        return min(self.brackets, key=lambda bracket: bracket.notional_floor, default=None)


class ServerTime(AsterModel):
    server_time_milliseconds: StrictInt = Field(alias="serverTime", gt=0)


class LeverageChange(AsterModel):
    symbol: str
    leverage: PositiveInt
