from decimal import Decimal

from pydantic import Field

from aster_futures_api.enums import KlineInterval
from aster_futures_api.models import AsterModel


class OrderBookDepthQuery(AsterModel):
    symbol: str
    limit: int


class AggregateTradesQuery(AsterModel):
    symbol: str
    start_time_milliseconds: int = Field(alias="startTime")
    end_time_milliseconds: int = Field(alias="endTime")
    limit: int


class AggregateTradesFromIdQuery(AsterModel):
    symbol: str
    from_aggregate_trade_id: int = Field(alias="fromId")
    limit: int


class KlinesQuery(AsterModel):
    symbol: str
    interval: KlineInterval
    end_time_milliseconds: int = Field(alias="endTime")
    limit: int


class MarkPriceKlinesQuery(AsterModel):
    symbol: str
    interval: KlineInterval
    start_time_milliseconds: int = Field(alias="startTime")
    limit: int


class FundingRatesQuery(AsterModel):
    symbol: str
    start_time_milliseconds: int = Field(alias="startTime")
    limit: int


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


class PriceTicker(AsterModel):
    symbol: str
    price: Decimal
    time_milliseconds: int = Field(alias="time")


class MarkPrice(AsterModel):
    symbol: str
    mark_price: Decimal
    index_price: Decimal
    last_funding_rate: Decimal | None = None
    next_funding_time_milliseconds: int = Field(alias="nextFundingTime")
    time_milliseconds: int = Field(alias="time")


class BookTicker(AsterModel):
    symbol: str
    bid_price: Decimal
    bid_quantity: Decimal = Field(alias="bidQty")
    ask_price: Decimal
    ask_quantity: Decimal = Field(alias="askQty")
    time_milliseconds: int = Field(alias="time")


class OrderBook(AsterModel):
    event_time_milliseconds: int = Field(alias="E")
    transaction_time_milliseconds: int = Field(alias="T")
    bids: list[tuple[Decimal, Decimal]]
    asks: list[tuple[Decimal, Decimal]]


class AggregateTrade(AsterModel):
    aggregate_trade_id: int = Field(alias="a")
    time_milliseconds: int = Field(alias="T")
    price: Decimal = Field(alias="p")
    quantity: Decimal = Field(alias="q")
    buyer_is_maker: bool = Field(alias="m")


class FundingRate(AsterModel):
    symbol: str
    funding_rate: Decimal
    funding_time_milliseconds: int = Field(alias="fundingTime")


class Contract(AsterModel):
    symbol: str
    status: str
    contract_type: str
    base_asset: str
    quote_asset: str
    onboard_date_milliseconds: int = Field(alias="onboardDate")
    symbol_type: int
    underlying_sub_types: list[str] = Field(alias="underlyingSubType")
    tags: list[str]
    channel: str
    filters: list[dict[str, str | int]]


class ExchangeInformation(AsterModel):
    symbols: list[Contract]
