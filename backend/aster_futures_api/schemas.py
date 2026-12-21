from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from enum import StrEnum
import re
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, field_validator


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
    STOP_MARKET = "STOP_MARKET"
    TRAILING_STOP_MARKET = "TRAILING_STOP_MARKET"


class TimeInForce(StrEnum):
    GOOD_TILL_CANCEL = "GTC"
    GOOD_TILL_CROSSING = "GTX"
    IMMEDIATE_OR_CANCEL = "IOC"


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


class SentOrderOutcome(StrEnum):
    FILLED = "filled"
    NOT_FILLED = "not_filled"
    UNRESOLVED = "unresolved"


GONE_ORDER_STATUSES = frozenset({OrderStatus.CANCELED, OrderStatus.EXPIRED, OrderStatus.REJECTED})
FINAL_ORDER_STATUSES = GONE_ORDER_STATUSES | {OrderStatus.FILLED}
RESTING_ORDER_STATUSES = frozenset({OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED})


class AsterApiError(Exception):
    def __init__(self, *, status_code: int | None, error_code: int | None, error_message: str) -> None:
        super().__init__(f"Aster error {error_code} over HTTP {status_code}: {error_message}")
        self.status_code = status_code
        self.error_code = error_code
        self.error_message = error_message


class AsterResponseError(AsterApiError):
    pass


class AsterRequestRejectedError(AsterApiError):
    pass


class AsterNotExecutedError(AsterRequestRejectedError):
    pass


class AsterAccountHaltedError(AsterRequestRejectedError):
    pass


class AsterMarginSetupNotAppliedError(AsterRequestRejectedError):
    pass


class AsterRateLimitedError(AsterRequestRejectedError):
    def __init__(
        self,
        *,
        status_code: int | None,
        error_code: int | None,
        error_message: str,
        retry_after_seconds: float,
    ) -> None:
        super().__init__(status_code=status_code, error_code=error_code, error_message=error_message)
        self.retry_after_seconds = retry_after_seconds


class AsterIpBannedError(AsterRateLimitedError):
    pass


class AsterOutcomeUnknownError(AsterApiError):
    pass


class AsterOrderOutcomeUnknownError(AsterOutcomeUnknownError):
    def __init__(self, *, symbol: str, client_order_id: str, sent_at_milliseconds: int, last_error: Exception) -> None:
        super().__init__(
            status_code=last_error.status_code if isinstance(last_error, AsterApiError) else None,
            error_code=last_error.error_code if isinstance(last_error, AsterApiError) else None,
            error_message=f"{symbol} order {client_order_id} has an unknown outcome: {last_error!r}",
        )
        self.symbol = symbol
        self.client_order_id = client_order_id
        self.sent_at_milliseconds = sent_at_milliseconds
        self.last_error = last_error


UNKNOWN_ERROR_CODE = -1000
DISCONNECTED_ERROR_CODE = -1001
UNAUTHORIZED_ERROR_CODE = -1002
RATE_LIMIT_ERROR_CODE = -1003
UNEXPECTED_RESPONSE_ERROR_CODE = -1006
BACKEND_TIMEOUT_ERROR_CODE = -1007
ORDER_RATE_LIMIT_ERROR_CODE = -1015
INVALID_SIGNATURE_ERROR_CODE = -1022
INVALID_SYMBOL_ERROR_CODE = -1121
ORDER_DOES_NOT_EXIST_ERROR_CODE = -2013
USER_IN_LIQUIDATION_ERROR_CODE = -2023
MARGIN_TYPE_ALREADY_SET_ERROR_CODE = -4046
POSITION_SIDE_MISMATCH_ERROR_CODE = -4061
REDUCE_ONLY_PERMISSION_ERROR_CODE = -4087
NONCE_EXPIRED_ERROR_CODE = -4225
NONCE_WINDOW_PASSED_ERROR_CODE = -4227
DEPOSIT_REQUIRED_ERROR_CODE = -5050

RATE_LIMITED_HTTP_STATUS = 429
IP_BANNED_HTTP_STATUS = 418
FIRST_SERVER_ERROR_HTTP_STATUS = 500
SUCCESS_BODY_CODE = 200

OUTCOME_UNKNOWN_ERROR_CODES = frozenset(
    {UNKNOWN_ERROR_CODE, DISCONNECTED_ERROR_CODE, UNEXPECTED_RESPONSE_ERROR_CODE, BACKEND_TIMEOUT_ERROR_CODE}
)
NOT_EXECUTED_ERROR_CODES = frozenset(
    {NONCE_WINDOW_PASSED_ERROR_CODE, NONCE_EXPIRED_ERROR_CODE, INVALID_SIGNATURE_ERROR_CODE}
)
ACCOUNT_HALTED_ERROR_CODES = frozenset(
    {
        UNAUTHORIZED_ERROR_CODE,
        USER_IN_LIQUIDATION_ERROR_CODE,
        POSITION_SIDE_MISMATCH_ERROR_CODE,
        REDUCE_ONLY_PERMISSION_ERROR_CODE,
        DEPOSIT_REQUIRED_ERROR_CODE,
    }
)
RATE_LIMITED_ERROR_CODES = frozenset({RATE_LIMIT_ERROR_CODE, ORDER_RATE_LIMIT_ERROR_CODE})

RATE_LIMIT_DEFAULT_BACKOFF_SECONDS = 60.0
IP_BAN_SHORTEST_SECONDS = 120.0
IP_BAN_LONGEST_SECONDS = 3 * 24 * 60 * 60.0
BANNED_UNTIL_PATTERN = re.compile(r"banned until (\d{13})")
MILLISECONDS_PER_SECOND = 1000


class AsterModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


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
    def read_lowercase_margin_type(cls, value: object) -> object:
        return {"cross": MarginType.CROSSED, "isolated": MarginType.ISOLATED}.get(str(value).lower(), value)

    @property
    def direction(self) -> int:
        return 1 if self.position_side is PositionSide.LONG else -1


def held_quantity_of_positions(positions: list[Position], *, symbol: str, position_side: PositionSide) -> Decimal:
    return sum(
        (
            abs(position.position_amount)
            for position in positions
            if position.symbol == symbol and position.position_side is position_side
        ),
        Decimal(0),
    )


class OpenOrder(AsterModel):
    order_id: int = Field(alias="orderId")
    client_order_id: str = Field(alias="clientOrderId")
    symbol: str
    side: OrderSide
    position_side: PositionSide = Field(alias="positionSide")
    order_type: str = Field(alias="type")
    price: Decimal
    original_quantity: Decimal = Field(alias="origQty")
    stop_price: Decimal = Field(alias="stopPrice")
    close_position: bool = Field(alias="closePosition")
    status: str


class PlacedOrder(AsterModel):
    order_id: int = Field(alias="orderId")
    client_order_id: str = Field(alias="clientOrderId")
    status: str
    executed_quantity: Decimal = Field(default=Decimal(0), alias="executedQty")
    average_price: Decimal = Field(default=Decimal(0), alias="avgPrice")
    order_time_milliseconds: int | None = Field(default=None, alias="time")

    @property
    def is_final(self) -> bool:
        return self.status in FINAL_ORDER_STATUSES

    @property
    def is_resting(self) -> bool:
        return self.status in RESTING_ORDER_STATUSES

    @property
    def is_filled(self) -> bool:
        return self.status == OrderStatus.FILLED

    @property
    def is_settled(self) -> bool:
        if not self.is_final or "executed_quantity" not in self.model_fields_set:
            return False
        if self.executed_quantity == 0:
            return not self.is_filled
        return self.executed_quantity > 0 and self.average_price > 0


@dataclass(frozen=True, slots=True)
class SentOrderResolution:
    outcome: SentOrderOutcome
    order: PlacedOrder | None


class UserTrade(AsterModel):
    trade_id: int = Field(alias="id")
    order_id: int = Field(alias="orderId")
    side: OrderSide
    position_side: PositionSide = Field(alias="positionSide")
    price: Decimal
    quantity: Decimal = Field(alias="qty")
    commission: Decimal = Decimal(0)
    commission_asset: str = Field(alias="commissionAsset")
    time_milliseconds: int = Field(alias="time")


class MarketQuote(AsterModel):
    symbol: str
    time_milliseconds: int = Field(alias="time")


class TickerPrice(MarketQuote):
    price: Decimal


class BookTicker(MarketQuote):
    bid_price: Decimal = Field(alias="bidPrice")
    bid_quantity: Decimal = Field(alias="bidQty")
    ask_price: Decimal = Field(alias="askPrice")
    ask_quantity: Decimal = Field(alias="askQty")


class OrderBookDepth(AsterModel):
    event_time_milliseconds: int = Field(alias="E")
    transaction_time_milliseconds: int = Field(alias="T")
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]


class AggregateTrade(AsterModel):
    aggregate_id: int = Field(alias="a", ge=0)
    time_milliseconds: int = Field(alias="T", gt=0)
    price: Decimal = Field(alias="p", gt=0)
    quantity: Decimal = Field(alias="q", gt=0)
    buyer_is_maker: bool = Field(alias="m")


class Kline(AsterModel):
    open_time_milliseconds: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    close_time_milliseconds: int
    quote_volume: Decimal
    trade_count: int
    taker_buy_volume: Decimal
    taker_buy_quote_volume: Decimal


KLINE_ROWS = TypeAdapter(list[list[int | str]])


def klines_from_rows(body: object) -> list[Kline]:
    return [
        Kline(
            open_time_milliseconds=int(row[0]),
            open=Decimal(str(row[1])),
            high=Decimal(str(row[2])),
            low=Decimal(str(row[3])),
            close=Decimal(str(row[4])),
            volume=Decimal(str(row[5])),
            close_time_milliseconds=int(row[6]),
            quote_volume=Decimal(str(row[7])),
            trade_count=int(row[8]),
            taker_buy_volume=Decimal(str(row[9])),
            taker_buy_quote_volume=Decimal(str(row[10])),
        )
        for row in KLINE_ROWS.validate_python(body)
    ]


class SymbolFilter(AsterModel):
    filter_type: str = Field(alias="filterType")
    tick_size: Decimal | None = Field(default=None, alias="tickSize")
    step_size: Decimal | None = Field(default=None, alias="stepSize")
    minimum_quantity: Decimal | None = Field(default=None, alias="minQty")
    minimum_notional: Decimal | None = Field(default=None, alias="notional")
    maximum_price: Decimal | None = Field(default=None, alias="maxPrice")
    multiplier_up: Decimal | None = Field(default=None, alias="multiplierUp")


NON_CRYPTO_SYMBOL_TYPE = 1
NON_CRYPTO_UNDERLYING_SUB_TYPES = frozenset({"STOCK", "ETF", "Commodities"})


class SymbolInformation(AsterModel):
    symbol: str
    status: str = ""
    contract_type: str = Field(default="", alias="contractType")
    quote_asset: str = Field(default="", alias="quoteAsset")
    onboard_date_milliseconds: int = Field(default=0, alias="onboardDate")
    symbol_type: int | None = Field(default=None, alias="symbolType")
    underlying_sub_types: tuple[str, ...] = Field(default=(), alias="underlyingSubType")
    filters: list[SymbolFilter]

    @property
    def is_non_crypto(self) -> bool:
        return self.symbol_type == NON_CRYPTO_SYMBOL_TYPE or bool(
            NON_CRYPTO_UNDERLYING_SUB_TYPES.intersection(self.underlying_sub_types)
        )


class ExchangeInformation(AsterModel):
    symbols: list[SymbolInformation]


class SymbolLabels(AsterModel):
    symbol: str
    base_asset: str = Field(default="", alias="baseAsset")
    onboard_date_milliseconds: int = Field(default=0, alias="onboardDate")
    underlying_sub_types: tuple[str, ...] = Field(default=(), alias="underlyingSubType")
    tags: tuple[str, ...] = ()
    channel: str = ""


class ExchangeLabels(AsterModel):
    symbols: list[SymbolLabels]


class SymbolRules(AsterModel):
    price_tick_size: Decimal
    quantity_step_size: Decimal
    minimum_quantity: Decimal
    minimum_notional: Decimal
    buy_price_multiplier_up: Decimal

    def quantity_floored_to_step(self, quantity: Decimal) -> Decimal:
        if quantity <= 0:
            return Decimal(0)
        return (quantity / self.quantity_step_size).to_integral_value(rounding=ROUND_DOWN) * self.quantity_step_size

    def quantity_for_notional(self, notional: Decimal, *, price: Decimal) -> Decimal:
        return self.quantity_floored_to_step(notional / price)

    def quantity_for_notional_at_least_minimum(self, notional: Decimal, *, price: Decimal) -> Decimal:
        quantity = self.quantity_for_notional(notional, price=price)
        if quantity * price >= self.minimum_notional:
            return quantity
        steps = (self.minimum_notional / price / self.quantity_step_size).to_integral_value(rounding=ROUND_UP)
        return steps * self.quantity_step_size

    def price_floored_to_tick(self, price: Decimal) -> Decimal:
        return (price / self.price_tick_size).to_integral_value(rounding=ROUND_DOWN) * self.price_tick_size

    def buy_price_cap(self, mark_price: Decimal) -> Decimal:
        return self.price_floored_to_tick(mark_price * self.buy_price_multiplier_up)


class MarkPriceIndex(MarketQuote):
    mark_price: Decimal = Field(alias="markPrice")
    index_price: Decimal = Field(alias="indexPrice")
    last_funding_rate: Decimal | None = Field(default=None, alias="lastFundingRate")
    next_funding_time_milliseconds: int = Field(alias="nextFundingTime")


class FundingRate(AsterModel):
    symbol: str
    funding_rate: Decimal = Field(alias="fundingRate")
    funding_time_milliseconds: int = Field(alias="fundingTime")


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
    brackets: list[LeverageBracket]

    @property
    def first_bracket(self) -> LeverageBracket | None:
        if not self.brackets:
            return None
        return min(self.brackets, key=lambda bracket: bracket.notional_floor)


class ServerTime(AsterModel):
    server_time_milliseconds: int = Field(alias="serverTime")


class LeverageChange(AsterModel):
    symbol: str
    leverage: int


def zero_when_empty(value: object) -> object:
    return 0 if value is None or value == "" else value


class StreamModel(AsterModel):
    model_config = ConfigDict(allow_inf_nan=False, str_min_length=1)


class MarkPriceUpdate(StreamModel):
    symbol: str = Field(alias="s")
    event_time_milliseconds: int = Field(alias="E", gt=0)
    mark_price: Decimal = Field(alias="p", gt=0)
    index_price: Decimal = Field(alias="i")
    funding_rate: Annotated[Decimal, BeforeValidator(zero_when_empty)] = Field(alias="r")
    next_funding_time_milliseconds: int | None = Field(default=None, alias="T")


class LiquidationOrder(StreamModel):
    symbol: str = Field(alias="s")
    side: str = Field(alias="S")
    order_type: str = Field(alias="o")
    price: float = Field(alias="p")
    average_price: float = Field(alias="ap")
    quantity: float = Field(alias="q")
    filled_quantity: float = Field(alias="z")
    status: str = Field(alias="X")
    trade_time_milliseconds: int = Field(alias="T")


class LiquidationEvent(StreamModel):
    event_time_milliseconds: int = Field(alias="E")
    order: LiquidationOrder = Field(alias="o")


class StreamKline(StreamModel):
    symbol: str = Field(alias="s")
    open_time_milliseconds: int = Field(alias="t")
    close_time_milliseconds: int = Field(alias="T")
    open: float = Field(alias="o")
    high: float = Field(alias="h")
    low: float = Field(alias="l")
    close: float = Field(alias="c")
    volume: float = Field(alias="v")
    quote_volume: float = Field(alias="q")
    trade_count: int = Field(alias="n")
    taker_buy_volume: float = Field(alias="V")
    taker_buy_quote_volume: float = Field(alias="Q")
    is_closed: bool = Field(alias="x")


class KlineEvent(StreamModel):
    kline: StreamKline = Field(alias="k")


class BookTickerUpdate(StreamModel):
    symbol: str = Field(alias="s")
    event_time_milliseconds: int = Field(alias="E")
    bid_price: float = Field(alias="b")
    bid_quantity: float = Field(alias="B")
    ask_price: float = Field(alias="a")
    ask_quantity: float = Field(alias="A")
