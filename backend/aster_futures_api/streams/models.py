from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, StrictBool, StrictInt, WebsocketUrl, field_validator

from aster_futures_api.enums import KlineInterval, OrderSide, OrderStatus, OrderType
from aster_futures_api.models import Kline, Symbol
from aster_futures_api.streams.enums import StreamEventKind


class StreamSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    stream_url: WebsocketUrl = WebsocketUrl("wss://fstream.asterdex.com/stream?streams=")
    ping_interval_seconds: int = Field(default=15, gt=0)
    open_timeout_seconds: int = Field(default=30, gt=0)
    mark_timeout_seconds: int = Field(default=5, gt=0)
    book_timeout_seconds: int = Field(default=15, gt=0)
    kline_timeout_seconds: int = Field(default=120, gt=0)
    reconnect_seconds: int = Field(default=3, gt=0)
    maximum_reconnect_seconds: int = Field(default=30, gt=0)
    warning_interval_seconds: int = Field(default=600, gt=0)


class StreamEvent(BaseModel):
    stream: str
    channels: tuple[str, ...]
    kind: StreamEventKind
    reason: str | None = None
    dropped: NonNegativeInt = 0


class MarkPriceUpdate(BaseModel):
    model_config = ConfigDict(validate_by_name=True, frozen=True, allow_inf_nan=False)

    event_time_milliseconds: StrictInt = Field(validation_alias="E", gt=0)
    symbol: Symbol = Field(validation_alias="s")
    mark_price: Decimal = Field(validation_alias="p", gt=0)
    index_price: Decimal = Field(validation_alias="i", ge=0)
    funding_rate: Decimal | None = Field(default=None, validation_alias="r")
    next_funding_time_milliseconds: StrictInt | None = Field(default=None, validation_alias="T", ge=0)

    @field_validator("funding_rate", mode="before")
    @classmethod
    def read_funding_rate(cls, value: object) -> object:
        return None if value == "" else value


class LiquidationOrder(BaseModel):
    symbol: Symbol = Field(validation_alias="s")
    side: OrderSide = Field(validation_alias="S")
    order_type: OrderType = Field(validation_alias="o")
    price: Decimal = Field(validation_alias="p", ge=0)
    average_price: Decimal = Field(validation_alias="ap", ge=0)
    quantity: Decimal = Field(validation_alias="q", gt=0)
    filled_quantity: Decimal = Field(validation_alias="z", ge=0)
    status: OrderStatus = Field(validation_alias="X")
    trade_time_milliseconds: StrictInt = Field(validation_alias="T", gt=0)


class LiquidationEvent(BaseModel):
    event_time_milliseconds: StrictInt = Field(validation_alias="E", gt=0)
    order: LiquidationOrder = Field(validation_alias="o")


class StreamKline(Kline):
    symbol: Symbol = Field(validation_alias="s")
    interval: Literal[KlineInterval.MINUTE] = Field(validation_alias="i")
    is_closed: StrictBool = Field(validation_alias="x")


class KlineEvent(BaseModel):
    event_time_milliseconds: StrictInt = Field(validation_alias="E", gt=0)
    symbol: Symbol = Field(validation_alias="s")
    kline: StreamKline = Field(validation_alias="k")


class BookTickerUpdate(BaseModel):
    event_time_milliseconds: StrictInt = Field(validation_alias="E", gt=0)
    symbol: Symbol = Field(validation_alias="s")
    bid_price: Decimal = Field(validation_alias="b", ge=0)
    bid_quantity: Decimal = Field(validation_alias="B", ge=0)
    ask_price: Decimal = Field(validation_alias="a", ge=0)
    ask_quantity: Decimal = Field(validation_alias="A", ge=0)


class StreamMessage[Payload](BaseModel):
    stream: str
    data: Payload
