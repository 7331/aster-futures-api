from decimal import Decimal
from typing import Annotated, Self

from pydantic import Field, PositiveInt, StrictInt, model_validator

from aster_futures_api.enums import KlineInterval
from aster_futures_api.models import AsterModel, Symbol, SymbolQuery


class OrderBookDepthQuery(SymbolQuery):
    limit: PositiveInt


class AggregateTradesQuery(SymbolQuery):
    start_time_milliseconds: int = Field(ge=0, serialization_alias="startTime")
    end_time_milliseconds: int = Field(ge=0, serialization_alias="endTime")
    limit: PositiveInt

    @model_validator(mode="after")
    def validate_time_range(self) -> Self:
        if self.end_time_milliseconds < self.start_time_milliseconds:
            raise ValueError("The end time precedes the start time")
        return self


class AggregateTradesFromIdQuery(SymbolQuery):
    from_aggregate_trade_id: int = Field(ge=0, serialization_alias="fromId")
    limit: PositiveInt


class KlinesQuery(SymbolQuery):
    interval: KlineInterval
    end_time_milliseconds: int = Field(ge=0, serialization_alias="endTime")
    limit: PositiveInt


class MarkPriceKlinesQuery(SymbolQuery):
    interval: KlineInterval
    start_time_milliseconds: int = Field(ge=0, serialization_alias="startTime")
    limit: PositiveInt


class FundingRatesQuery(SymbolQuery):
    start_time_milliseconds: int = Field(ge=0, serialization_alias="startTime")
    limit: PositiveInt


class PriceTicker(AsterModel, strict=True, extra="forbid"):
    symbol: Symbol
    price: Decimal = Field(gt=0)
    time_milliseconds: int = Field(alias="time", gt=0)


class MarkPrice(AsterModel, strict=True):
    symbol: Symbol
    mark_price: Decimal = Field(gt=0)
    index_price: Decimal = Field(ge=0)
    last_funding_rate: Decimal | None = None
    next_funding_time_milliseconds: int = Field(alias="nextFundingTime", ge=0)
    time_milliseconds: int = Field(alias="time", gt=0)


class BookTicker(AsterModel, strict=True):
    symbol: Symbol
    bid_price: Decimal = Field(ge=0)
    bid_quantity: Decimal = Field(alias="bidQty", ge=0)
    ask_price: Decimal = Field(ge=0)
    ask_quantity: Decimal = Field(alias="askQty", ge=0)
    time_milliseconds: int = Field(alias="time", gt=0)


type PriceLevel = tuple[Annotated[Decimal, Field(gt=0)], Annotated[Decimal, Field(ge=0)]]


class OrderBook(AsterModel, strict=True):
    event_time_milliseconds: int = Field(alias="E", gt=0)
    transaction_time_milliseconds: int = Field(alias="T", gt=0)
    bids: tuple[PriceLevel, ...]
    asks: tuple[PriceLevel, ...]


class AggregateTrade(AsterModel, strict=True):
    aggregate_id: int = Field(alias="a", ge=0)
    time_milliseconds: int = Field(alias="T", gt=0)
    price: Decimal = Field(alias="p", gt=0)
    quantity: Decimal = Field(alias="q", gt=0)
    buyer_is_maker: bool = Field(alias="m")


class FundingRate(AsterModel, strict=True):
    symbol: Symbol
    funding_rate: Decimal
    funding_time_milliseconds: int = Field(alias="fundingTime", gt=0)


class SymbolFilter(AsterModel):
    filter_type: str = Field(min_length=1)
    tick_size: Decimal | None = None
    minimum_price: Decimal | None = Field(None, alias="minPrice")
    maximum_price: Decimal | None = Field(None, alias="maxPrice")
    step_size: Decimal | None = None
    minimum_quantity: Decimal | None = Field(None, alias="minQty")
    maximum_quantity: Decimal | None = Field(None, alias="maxQty")
    notional: Decimal | None = None
    multiplier_up: Decimal | None = None
    multiplier_down: Decimal | None = None


class Contract(AsterModel):
    symbol: Symbol
    status: str
    contract_type: str
    base_asset: str
    quote_asset: str
    onboard_date_milliseconds: StrictInt = Field(alias="onboardDate", ge=0)
    symbol_type: int
    underlying_sub_types: tuple[str, ...] = Field(alias="underlyingSubType")
    tags: tuple[str, ...]
    channel: str
    filters: tuple[SymbolFilter, ...] = ()


class ExchangeInformation(AsterModel):
    symbols: tuple[Contract, ...] = Field(min_length=1)
    timezone: str | None = None
    server_time_milliseconds: StrictInt | None = Field(None, alias="serverTime", gt=0)
