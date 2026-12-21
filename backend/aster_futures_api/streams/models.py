from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from aster_futures_api.enums import KlineInterval, OrderSide, OrderStatus, OrderType
from aster_futures_api.models import (
    AsterResponse,
    Kline,
    NonNegativeAmount,
    PositiveAmount,
    Symbol,
    TimestampMilliseconds,
)
from aster_futures_api.streams.enums import StreamEventKind


class StreamEvent(AsterResponse):
    stream: str
    channels: tuple[str, ...]
    kind: StreamEventKind
    reason: str | None = None
    dropped: NonNegativeInt = 0


class StreamUpdate(AsterResponse):
    model_config = ConfigDict(str_min_length=1)
    event_time_milliseconds: TimestampMilliseconds = Field(alias="E")


class MarkPriceUpdate(StreamUpdate):
    symbol: Symbol = Field(alias="s")
    mark_price: PositiveAmount = Field(alias="p")
    index_price: NonNegativeAmount = Field(alias="i")
    funding_rate: Decimal | None = Field(default=None, alias="r")
    next_funding_time_milliseconds: StrictInt | None = Field(default=None, alias="T", ge=0)

    @field_validator("funding_rate", mode="before")
    @classmethod
    def parse_funding_rate(cls, value: object) -> object:
        return None if value == "" else value


class LiquidationOrder(AsterResponse):
    symbol: Symbol = Field(alias="s")
    side: OrderSide = Field(alias="S")
    order_type: OrderType = Field(alias="o")
    price: NonNegativeAmount = Field(alias="p")
    average_price: NonNegativeAmount = Field(alias="ap")
    quantity: PositiveAmount = Field(alias="q")
    filled_quantity: NonNegativeAmount = Field(alias="z")
    status: OrderStatus = Field(alias="X")
    trade_time_milliseconds: TimestampMilliseconds = Field(alias="T")


class LiquidationEvent(StreamUpdate):
    order: LiquidationOrder = Field(alias="o")


class StreamKline(Kline):
    symbol: Symbol = Field(alias="s")
    interval: Literal[KlineInterval.MINUTE] = Field(alias="i")
    is_closed: StrictBool = Field(alias="x")


class KlineEvent(StreamUpdate):
    symbol: Symbol = Field(alias="s")
    kline: StreamKline = Field(alias="k")

    @model_validator(mode="after")
    def validate_symbol(self) -> Self:
        if self.symbol != self.kline.symbol:
            raise ValueError("Kline symbols disagree")
        return self


class BookTickerUpdate(StreamUpdate):
    symbol: Symbol = Field(alias="s")
    bid_price: NonNegativeAmount = Field(alias="b")
    bid_quantity: NonNegativeAmount = Field(alias="B")
    ask_price: NonNegativeAmount = Field(alias="a")
    ask_quantity: NonNegativeAmount = Field(alias="A")


class StreamMessage[Payload](AsterResponse):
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
