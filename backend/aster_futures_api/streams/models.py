from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from aster_futures_api.enums import KlineInterval, OrderSide, OrderStatus, OrderType
from aster_futures_api.models import AsterModel
from aster_futures_api.streams.enums import StreamEventKind


class StreamSettings(BaseModel):
    stream_url: str = "wss://fstream.asterdex.com/stream?streams="
    ping_interval_seconds: int = 15
    open_timeout_seconds: int = 30
    mark_timeout_seconds: int = 5
    book_timeout_seconds: int = 15
    kline_timeout_seconds: int = 120
    reconnect_seconds: int = 3
    maximum_reconnect_seconds: int = 30
    warning_interval_seconds: int = 600


class StreamEvent(BaseModel):
    stream: str
    channels: tuple[str, ...]
    kind: StreamEventKind
    reason: str | None = None
    dropped: int = 0


class MarketUpdate(AsterModel):
    event_time_milliseconds: int = Field(alias="E")
    symbol: str = Field(alias="s")


class MarkPriceUpdate(MarketUpdate):
    mark_price: Decimal = Field(alias="p")
    index_price: Decimal = Field(alias="i")
    funding_rate: Decimal | None = Field(None, alias="r")
    next_funding_time_milliseconds: int | None = Field(None, alias="T")

    @field_validator("funding_rate", mode="before")
    @classmethod
    def read_funding_rate(cls, funding_rate: str) -> str | None:
        return funding_rate or None


class LiquidationOrder(AsterModel):
    symbol: str = Field(alias="s")
    side: OrderSide = Field(alias="S")
    order_type: OrderType = Field(alias="o")
    price: Decimal = Field(alias="p")
    average_price: Decimal = Field(alias="ap")
    quantity: Decimal = Field(alias="q")
    filled_quantity: Decimal = Field(alias="z")
    status: OrderStatus = Field(alias="X")
    trade_time_milliseconds: int = Field(alias="T")


class LiquidationEvent(AsterModel):
    event_time_milliseconds: int = Field(alias="E")
    order: LiquidationOrder = Field(alias="o")


class StreamKline(AsterModel):
    symbol: str = Field(alias="s")
    interval: KlineInterval = Field(alias="i")
    open_time_milliseconds: int = Field(alias="t")
    close_time_milliseconds: int = Field(alias="T")
    open: Decimal = Field(alias="o")
    high: Decimal = Field(alias="h")
    low: Decimal = Field(alias="l")
    close: Decimal = Field(alias="c")
    volume: Decimal = Field(alias="v")
    quote_volume: Decimal = Field(alias="q")
    trade_count: int = Field(alias="n")
    taker_buy_volume: Decimal = Field(alias="V")
    taker_buy_quote_volume: Decimal = Field(alias="Q")
    is_closed: bool = Field(alias="x")


class KlineEvent(MarketUpdate):
    kline: StreamKline = Field(alias="k")


class BookTickerUpdate(MarketUpdate):
    bid_price: Decimal = Field(alias="b")
    bid_quantity: Decimal = Field(alias="B")
    ask_price: Decimal = Field(alias="a")
    ask_quantity: Decimal = Field(alias="A")


class StreamMessage(BaseModel):
    stream: str
    data: object
