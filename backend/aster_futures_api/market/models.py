from decimal import Decimal
from typing import Annotated, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from aster_futures_api.enums import KlineInterval
from aster_futures_api.models import Query, Response, Symbol


class DepthQuery(Query):
    symbol: Symbol
    limit: StrictInt = Field(gt=0)


class AggregateTradesQuery(Query):
    symbol: Symbol
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    end_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="endTime")
    limit: StrictInt = Field(gt=0)

    @model_validator(mode="after")
    def validate_time_range(self) -> Self:
        if self.end_time_milliseconds < self.start_time_milliseconds:
            raise ValueError("The end time precedes the start time")
        return self


class AggregateTradesPage(Query):
    symbol: Symbol
    aggregate_id: StrictInt = Field(ge=0, serialization_alias="fromId")
    limit: StrictInt = Field(gt=0)


class KlinesQuery(Query):
    symbol: Symbol
    interval: KlineInterval
    end_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="endTime")
    limit: StrictInt = Field(gt=0)


class MarkPriceKlinesQuery(Query):
    symbol: Symbol
    interval: KlineInterval
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    limit: StrictInt = Field(gt=0)


class FundingRatesQuery(Query):
    symbol: Symbol
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    limit: StrictInt = Field(gt=0)


class PriceTicker(Response):
    symbol: Symbol
    price: Decimal = Field(gt=0)
    time_milliseconds: StrictInt = Field(alias="time", gt=0)


class MarkPrice(Response):
    symbol: Symbol
    mark_price: Decimal = Field(gt=0)
    index_price: Decimal = Field(ge=0)
    last_funding_rate: Decimal | None = None
    next_funding_time_milliseconds: StrictInt = Field(alias="nextFundingTime", ge=0)
    time_milliseconds: StrictInt = Field(alias="time", gt=0)


class BookTicker(Response):
    symbol: Symbol
    bid_price: Decimal = Field(ge=0)
    bid_quantity: Decimal = Field(alias="bidQty", ge=0)
    ask_price: Decimal = Field(ge=0)
    ask_quantity: Decimal = Field(alias="askQty", ge=0)
    time_milliseconds: StrictInt = Field(alias="time", gt=0)


type PriceLevel = tuple[Annotated[Decimal, Field(gt=0)], Annotated[Decimal, Field(ge=0)]]


class OrderBook(Response):
    event_time_milliseconds: StrictInt = Field(alias="E", gt=0)
    transaction_time_milliseconds: StrictInt = Field(alias="T", gt=0)
    bids: tuple[PriceLevel, ...]
    asks: tuple[PriceLevel, ...]


class AggregateTrade(Response):
    aggregate_id: StrictInt = Field(alias="a", ge=0)
    time_milliseconds: StrictInt = Field(alias="T", gt=0)
    price: Decimal = Field(alias="p", gt=0)
    quantity: Decimal = Field(alias="q", gt=0)
    buyer_is_maker: StrictBool = Field(alias="m")


class FundingRate(Response):
    symbol: Symbol
    funding_rate: Decimal
    funding_time_milliseconds: StrictInt = Field(alias="fundingTime", gt=0)


class SymbolFilter(Response):
    filter_type: str = Field(min_length=1)
    tick_size: Decimal | None = None
    minimum_price: Decimal | None = Field(default=None, alias="minPrice")
    maximum_price: Decimal | None = Field(default=None, alias="maxPrice")
    step_size: Decimal | None = None
    minimum_quantity: Decimal | None = Field(default=None, alias="minQty")
    maximum_quantity: Decimal | None = Field(default=None, alias="maxQty")
    notional: Decimal | None = None
    multiplier_up: Decimal | None = None
    multiplier_down: Decimal | None = None


class Contract(Response):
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


class ExchangeInformation(Response):
    symbols: tuple[Contract, ...] = Field(min_length=1)
    timezone: str | None = None
    server_time_milliseconds: StrictInt | None = Field(default=None, alias="serverTime", gt=0)
