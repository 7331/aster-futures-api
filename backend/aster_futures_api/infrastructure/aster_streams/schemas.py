from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)

from aster_futures_api.infrastructure.aster_api.schemas import (
    AsterModel,
    KlineInterval,
    NonNegativeAmount,
    OrderSide,
    OrderStatus,
    OrderType,
    PositiveAmount,
)


class StreamEventKind(StrEnum):
    CONNECTED = "connected"
    RECOVERED = "recovered"
    BAD_MESSAGE = "bad_message"
    STALLED = "stalled"
    RECONNECTING = "reconnecting"


class StreamEvent(AsterModel):
    stream: str
    kind: StreamEventKind
    reason: str | None = None
    dropped: NonNegativeInt = 0


class StreamUpdate(AsterModel):
    model_config = ConfigDict(str_min_length=1)
    event_time_milliseconds: PositiveInt = Field(alias="E")


class MarkPriceUpdate(StreamUpdate):
    symbol: str = Field(alias="s")
    mark_price: PositiveAmount = Field(alias="p")
    index_price: NonNegativeAmount = Field(alias="i")
    funding_rate: Decimal | None = Field(default=None, alias="r")
    next_funding_time_milliseconds: NonNegativeInt | None = Field(default=None, alias="T")

    @field_validator("funding_rate", mode="before")
    @classmethod
    def parse_funding_rate(cls, value: object) -> object:
        return None if value == "" else value


class LiquidationOrder(AsterModel):
    symbol: str = Field(alias="s", min_length=1)
    side: OrderSide = Field(alias="S")
    order_type: OrderType = Field(alias="o")
    price: NonNegativeAmount = Field(alias="p")
    average_price: NonNegativeAmount = Field(alias="ap")
    quantity: PositiveAmount = Field(alias="q")
    filled_quantity: NonNegativeAmount = Field(alias="z")
    status: OrderStatus = Field(alias="X")
    trade_time_milliseconds: PositiveInt = Field(alias="T")


class LiquidationEvent(StreamUpdate):
    order: LiquidationOrder = Field(alias="o")


class StreamKline(AsterModel):
    symbol: str = Field(alias="s", min_length=1)
    interval: Literal[KlineInterval.MINUTE] = Field(alias="i")
    open_time_milliseconds: PositiveInt = Field(alias="t")
    close_time_milliseconds: PositiveInt = Field(alias="T")
    open: PositiveAmount = Field(alias="o")
    high: PositiveAmount = Field(alias="h")
    low: PositiveAmount = Field(alias="l")
    close: PositiveAmount = Field(alias="c")
    volume: NonNegativeAmount = Field(alias="v")
    quote_volume: NonNegativeAmount = Field(alias="q")
    trade_count: NonNegativeInt = Field(alias="n")
    taker_buy_volume: NonNegativeAmount = Field(alias="V")
    taker_buy_quote_volume: NonNegativeAmount = Field(alias="Q")
    is_closed: StrictBool = Field(alias="x")

    @model_validator(mode="after")
    def validate_bar(self) -> Self:
        if self.close_time_milliseconds < self.open_time_milliseconds:
            raise ValueError("Kline closes before it opens")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Kline prices fall outside the high and low")
        return self


class KlineEvent(StreamUpdate):
    symbol: str = Field(alias="s")
    kline: StreamKline = Field(alias="k")

    @model_validator(mode="after")
    def validate_symbol(self) -> Self:
        if self.symbol != self.kline.symbol:
            raise ValueError("Kline symbols disagree")
        return self


class BookTickerUpdate(StreamUpdate):
    symbol: str = Field(alias="s")
    bid_price: NonNegativeAmount = Field(alias="b")
    bid_quantity: NonNegativeAmount = Field(alias="B")
    ask_price: NonNegativeAmount = Field(alias="a")
    ask_quantity: NonNegativeAmount = Field(alias="A")


class StreamMessage[Payload](AsterModel):
    stream: str
    data: Payload


class MarkMessage(StreamMessage[MarkPriceUpdate]):
    @model_validator(mode="after")
    def validate_channel(self) -> Self:
        if self.stream != f"{self.data.symbol.lower()}@markPrice@1s":
            raise ValueError("Mark symbol does not match the channel")
        return self


class KlineMessage(StreamMessage[KlineEvent]):
    @model_validator(mode="after")
    def validate_channel(self) -> Self:
        if self.stream != f"{self.data.symbol.lower()}@kline_{self.data.kline.interval}":
            raise ValueError("Kline does not match the channel")
        return self


def parse_mark(value: object) -> MarkPriceUpdate | None:
    try:
        return MarkPriceUpdate.model_validate(value)
    except ValidationError:
        return None


type MarkBatch = tuple[Annotated[MarkPriceUpdate | None, BeforeValidator(parse_mark)], ...]
