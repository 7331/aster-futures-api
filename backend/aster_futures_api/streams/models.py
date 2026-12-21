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

from aster_futures_api.enums import AsterKlineInterval, AsterOrderSide, AsterOrderStatus, AsterOrderType
from aster_futures_api.models import (
    AsterKline,
    AsterNonNegativeAmount,
    AsterPositiveAmount,
    AsterResponse,
    AsterSymbol,
    AsterTimestampMilliseconds,
)
from aster_futures_api.streams.enums import AsterStreamEventKind


class AsterStreamEvent(AsterResponse):
    stream: str
    channels: tuple[str, ...]
    kind: AsterStreamEventKind
    reason: str | None = None
    dropped: NonNegativeInt = 0


class AsterStreamUpdate(AsterResponse):
    model_config = ConfigDict(str_min_length=1)
    event_time_milliseconds: AsterTimestampMilliseconds = Field(alias="E")


class AsterMarkPriceUpdate(AsterStreamUpdate):
    symbol: AsterSymbol = Field(alias="s")
    mark_price: AsterPositiveAmount = Field(alias="p")
    index_price: AsterNonNegativeAmount = Field(alias="i")
    funding_rate: Decimal | None = Field(default=None, alias="r")
    next_funding_time_milliseconds: StrictInt | None = Field(default=None, alias="T", ge=0)

    @field_validator("funding_rate", mode="before")
    @classmethod
    def parse_funding_rate(cls, value: object) -> object:
        return None if value == "" else value


class AsterLiquidationOrder(AsterResponse):
    symbol: AsterSymbol = Field(alias="s")
    side: AsterOrderSide = Field(alias="S")
    order_type: AsterOrderType = Field(alias="o")
    price: AsterNonNegativeAmount = Field(alias="p")
    average_price: AsterNonNegativeAmount = Field(alias="ap")
    quantity: AsterPositiveAmount = Field(alias="q")
    filled_quantity: AsterNonNegativeAmount = Field(alias="z")
    status: AsterOrderStatus = Field(alias="X")
    trade_time_milliseconds: AsterTimestampMilliseconds = Field(alias="T")


class AsterLiquidationEvent(AsterStreamUpdate):
    order: AsterLiquidationOrder = Field(alias="o")


class AsterStreamKline(AsterKline):
    symbol: AsterSymbol = Field(alias="s")
    interval: Literal[AsterKlineInterval.MINUTE] = Field(alias="i")
    is_closed: StrictBool = Field(alias="x")


class AsterKlineEvent(AsterStreamUpdate):
    symbol: AsterSymbol = Field(alias="s")
    kline: AsterStreamKline = Field(alias="k")

    @model_validator(mode="after")
    def validate_symbol(self) -> Self:
        if self.symbol != self.kline.symbol:
            raise ValueError("Kline symbols disagree")
        return self


class AsterBookTickerUpdate(AsterStreamUpdate):
    symbol: AsterSymbol = Field(alias="s")
    bid_price: AsterNonNegativeAmount = Field(alias="b")
    bid_quantity: AsterNonNegativeAmount = Field(alias="B")
    ask_price: AsterNonNegativeAmount = Field(alias="a")
    ask_quantity: AsterNonNegativeAmount = Field(alias="A")


class AsterStreamMessage[Payload](AsterResponse):
    stream: str
    data: Payload


class AsterMarkMessage(AsterStreamMessage[AsterMarkPriceUpdate]):
    @model_validator(mode="after")
    def validate_channel(self) -> Self:
        if self.stream != f"{self.data.symbol.lower()}@markPrice@1s":
            raise ValueError("Mark symbol does not match the channel")
        return self


class AsterKlineMessage(AsterStreamMessage[AsterKlineEvent]):
    @model_validator(mode="after")
    def validate_channel(self) -> Self:
        if self.stream != f"{self.data.symbol.lower()}@kline_{self.data.kline.interval}":
            raise ValueError("Kline does not match the channel")
        return self


def parse_mark(value: object) -> AsterMarkPriceUpdate | None:
    try:
        return AsterMarkPriceUpdate.model_validate(value)
    except ValidationError:
        return None


type AsterMarkBatch = tuple[Annotated[AsterMarkPriceUpdate | None, BeforeValidator(parse_mark)], ...]
