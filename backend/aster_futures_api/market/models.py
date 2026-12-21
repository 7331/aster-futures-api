from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)

from aster_futures_api.enums import AsterKlineInterval
from aster_futures_api.models import (
    AsterKline,
    AsterNonNegativeAmount,
    AsterPositiveAmount,
    AsterResponse,
    AsterSymbol,
    AsterSymbolQuery,
    AsterSymbolResponse,
    AsterTimestampMilliseconds,
)


class AsterDepthQuery(AsterSymbolQuery):
    limit: StrictInt = Field(gt=0)


class AsterAggregateTradesQuery(AsterSymbolQuery):
    limit: StrictInt = Field(gt=0)
    aggregate_id: StrictInt | None = Field(default=None, ge=0, serialization_alias="fromId")
    start_time_milliseconds: StrictInt | None = Field(default=None, ge=0, serialization_alias="startTime")
    end_time_milliseconds: StrictInt | None = Field(default=None, ge=0, serialization_alias="endTime")

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.aggregate_id is not None:
            if self.start_time_milliseconds is not None or self.end_time_milliseconds is not None:
                raise ValueError("Choose a starting trade ID or a time range")
        elif (
            self.start_time_milliseconds is None
            or self.end_time_milliseconds is None
            or self.end_time_milliseconds < self.start_time_milliseconds
        ):
            raise ValueError("Expected an ordered trade time range")
        return self


class AsterKlinesQuery(AsterSymbolQuery):
    interval: AsterKlineInterval
    end_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="endTime")
    limit: StrictInt = Field(gt=0)


class AsterMarkPriceKlinesQuery(AsterSymbolQuery):
    interval: AsterKlineInterval
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    limit: StrictInt = Field(gt=0)


class AsterServerTime(AsterResponse):
    server_time_milliseconds: AsterTimestampMilliseconds = Field(alias="serverTime")


class AsterMarketQuote(AsterSymbolResponse):
    time_milliseconds: AsterTimestampMilliseconds = Field(alias="time")


class AsterTickerPrice(AsterMarketQuote):
    price: AsterPositiveAmount


class AsterMarkPriceIndex(AsterMarketQuote):
    mark_price: AsterPositiveAmount
    index_price: AsterNonNegativeAmount
    last_funding_rate: Decimal | None = None
    next_funding_time_milliseconds: StrictInt = Field(alias="nextFundingTime", ge=0)


class AsterBookTicker(AsterMarketQuote):
    bid_price: AsterNonNegativeAmount
    bid_quantity: AsterNonNegativeAmount = Field(alias="bidQty")
    ask_price: AsterNonNegativeAmount
    ask_quantity: AsterNonNegativeAmount = Field(alias="askQty")


class AsterOrderBookDepth(AsterResponse):
    event_time_milliseconds: AsterTimestampMilliseconds = Field(alias="E")
    transaction_time_milliseconds: AsterTimestampMilliseconds = Field(alias="T")
    bids: tuple[tuple[AsterPositiveAmount, AsterNonNegativeAmount], ...]
    asks: tuple[tuple[AsterPositiveAmount, AsterNonNegativeAmount], ...]


class AsterAggregateTrade(AsterResponse):
    aggregate_id: StrictInt = Field(alias="a", ge=0)
    time_milliseconds: AsterTimestampMilliseconds = Field(alias="T")
    price: AsterPositiveAmount = Field(alias="p")
    quantity: AsterPositiveAmount = Field(alias="q")
    buyer_is_maker: StrictBool = Field(alias="m")


class AsterFundingRate(AsterSymbolResponse):
    funding_rate: Decimal
    funding_time_milliseconds: AsterTimestampMilliseconds = Field(alias="fundingTime")


class AsterFundingRatesQuery(AsterSymbolQuery):
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    limit: StrictInt = Field(gt=0)


def read_kline_row(row: object) -> dict[str, object]:
    match row:
        case [start, opening, high, low, close, volume, end, quote, count, buys, buy_quote, str()]:
            return {
                "open_time_milliseconds": start,
                "open": opening,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "close_time_milliseconds": end,
                "quote_volume": quote,
                "trade_count": count,
                "taker_buy_volume": buys,
                "taker_buy_quote_volume": buy_quote,
            }
        case _:
            raise ValueError("Expected a twelve-field candle row")


type AsterMarketKline = Annotated[AsterKline, BeforeValidator(read_kline_row)]


class AsterSymbolFilter(AsterResponse):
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


class AsterSymbolInformation(AsterResponse):
    symbol: AsterSymbol
    status: str
    contract_type: str
    base_asset: str
    quote_asset: str
    onboard_date_milliseconds: StrictInt = Field(alias="onboardDate", ge=0)
    symbol_type: int
    underlying_sub_types: tuple[str, ...] = Field(alias="underlyingSubType")
    tags: tuple[str, ...]
    channel: str
    filters: tuple[AsterSymbolFilter, ...] = ()


class AsterExchangeInformation(AsterResponse):
    symbols: tuple[AsterSymbolInformation, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_symbols(self) -> Self:
        if len({item.symbol for item in self.symbols}) != len(self.symbols):
            raise ValueError("Aster returned duplicate symbol listings")
        return self
