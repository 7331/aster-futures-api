from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Self

from pydantic import (
    AliasPath,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

from aster_futures_api.enums import KlineInterval
from aster_futures_api.models import (
    AsterResponse,
    Kline,
    NonNegativeAmount,
    PositiveAmount,
    Symbol,
    SymbolQuery,
    TimestampMilliseconds,
    normalize_symbol,
)


class DepthQuery(SymbolQuery):
    limit: StrictInt = Field(gt=0)


class AggregateTradesQuery(SymbolQuery):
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


class KlinesQuery(SymbolQuery):
    interval: KlineInterval
    end_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="endTime")
    limit: StrictInt = Field(gt=0)


class MarkPriceKlinesQuery(SymbolQuery):
    interval: KlineInterval
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    limit: StrictInt = Field(gt=0)


class ServerTime(AsterResponse):
    server_time_milliseconds: TimestampMilliseconds = Field(alias="serverTime")


class MarketQuote(AsterResponse):
    symbol: Symbol
    time_milliseconds: TimestampMilliseconds = Field(alias="time")

    def require_symbol(self, *, symbol: str) -> None:
        if self.symbol != symbol:
            raise ValueError("The quote belongs to another symbol")


class TickerPrice(MarketQuote):
    price: PositiveAmount


class MarkPriceIndex(MarketQuote):
    mark_price: PositiveAmount
    index_price: NonNegativeAmount
    last_funding_rate: Decimal | None = None
    next_funding_time_milliseconds: StrictInt = Field(alias="nextFundingTime", ge=0)


class BookTicker(MarketQuote):
    bid_price: NonNegativeAmount
    bid_quantity: NonNegativeAmount = Field(alias="bidQty")
    ask_price: NonNegativeAmount
    ask_quantity: NonNegativeAmount = Field(alias="askQty")


class OrderBookDepth(AsterResponse):
    event_time_milliseconds: TimestampMilliseconds = Field(alias="E")
    transaction_time_milliseconds: TimestampMilliseconds = Field(alias="T")
    bids: tuple[tuple[PositiveAmount, NonNegativeAmount], ...]
    asks: tuple[tuple[PositiveAmount, NonNegativeAmount], ...]


class AggregateTrade(AsterResponse):
    aggregate_id: StrictInt = Field(alias="a", ge=0)
    time_milliseconds: TimestampMilliseconds = Field(alias="T")
    price: PositiveAmount = Field(alias="p")
    quantity: PositiveAmount = Field(alias="q")
    buyer_is_maker: StrictBool = Field(alias="m")


class FundingRate(AsterResponse):
    symbol: Symbol
    funding_rate: Decimal
    funding_time_milliseconds: TimestampMilliseconds = Field(alias="fundingTime")


class FundingRatesQuery(SymbolQuery):
    start_time_milliseconds: StrictInt = Field(ge=0, serialization_alias="startTime")
    limit: StrictInt = Field(gt=0)

    def require_symbols(self, rates: list[FundingRate]) -> None:
        if any(rate.symbol != self.symbol for rate in rates):
            raise ValueError("Funding rates belong to another symbol")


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


type MarketKline = Annotated[Kline, BeforeValidator(read_kline_row)]


class LimitOrderSizing(AsterResponse):
    model_config = ConfigDict(extra="ignore", revalidate_instances="subclass-instances")
    price_tick_size: PositiveAmount = Field(validation_alias=AliasPath("PRICE_FILTER", "tickSize"))
    quantity_step_size: PositiveAmount = Field(validation_alias=AliasPath("LOT_SIZE", "stepSize"))
    minimum_quantity: PositiveAmount = Field(validation_alias=AliasPath("LOT_SIZE", "minQty"))
    minimum_notional: NonNegativeAmount = Field(validation_alias=AliasPath("MIN_NOTIONAL", "notional"))
    buy_price_multiplier_up: PositiveAmount = Field(validation_alias=AliasPath("PERCENT_PRICE", "multiplierUp"))

    def floor_quantity(self, quantity: Decimal) -> Decimal:
        if not quantity.is_finite() or quantity < 0:
            raise ValueError("Expected a finite nonnegative quantity")
        return quantity // self.quantity_step_size * self.quantity_step_size

    def get_minimum_limit_quantity(self, *, price: Decimal) -> Decimal:
        if not price.is_finite() or price <= 0:
            raise ValueError("Expected a finite positive price")
        minimum = max(self.minimum_quantity, self.minimum_notional / price)
        steps = (minimum / self.quantity_step_size).to_integral_value(rounding=ROUND_CEILING)
        return steps * self.quantity_step_size

    def floor_quantity_for_notional(self, notional: Decimal, *, price: Decimal) -> Decimal:
        if not notional.is_finite() or notional <= 0 or not price.is_finite() or price <= 0:
            raise ValueError("Expected a finite positive notional and price")
        return notional // (price * self.quantity_step_size) * self.quantity_step_size

    def floor_price(self, price: Decimal) -> Decimal:
        if not price.is_finite() or price <= 0:
            raise ValueError("Expected a finite positive price")
        return price // self.price_tick_size * self.price_tick_size

    def get_percent_price_limit(self, mark_price: Decimal) -> Decimal:
        if not mark_price.is_finite() or mark_price <= 0:
            raise ValueError("Expected a finite positive mark price")
        return self.floor_price(mark_price * self.buy_price_multiplier_up)


class SymbolRules(LimitOrderSizing):
    minimum_price: NonNegativeAmount = Field(validation_alias=AliasPath("PRICE_FILTER", "minPrice"))
    maximum_price: PositiveAmount = Field(validation_alias=AliasPath("PRICE_FILTER", "maxPrice"))
    maximum_quantity: PositiveAmount = Field(validation_alias=AliasPath("LOT_SIZE", "maxQty"))
    market_quantity_step_size: PositiveAmount = Field(validation_alias=AliasPath("MARKET_LOT_SIZE", "stepSize"))
    minimum_market_quantity: PositiveAmount = Field(validation_alias=AliasPath("MARKET_LOT_SIZE", "minQty"))
    maximum_market_quantity: PositiveAmount = Field(validation_alias=AliasPath("MARKET_LOT_SIZE", "maxQty"))
    sell_price_multiplier_down: PositiveAmount = Field(validation_alias=AliasPath("PERCENT_PRICE", "multiplierDown"))

    @model_validator(mode="after")
    def validate_limits(self) -> Self:
        if (
            self.minimum_price > self.maximum_price
            or self.minimum_quantity > self.maximum_quantity
            or self.minimum_market_quantity > self.maximum_market_quantity
            or self.sell_price_multiplier_down > self.buy_price_multiplier_up
        ):
            raise ValueError("A trading minimum exceeds its maximum")
        return self

    def floor_market_quantity(self, quantity: Decimal) -> Decimal:
        if not quantity.is_finite() or quantity < 0:
            raise ValueError("Expected a finite nonnegative market quantity")
        return quantity // self.market_quantity_step_size * self.market_quantity_step_size

    def get_buy_price_cap(self, mark_price: Decimal) -> Decimal:
        return min(self.floor_price(self.maximum_price), self.get_percent_price_limit(mark_price))


class SymbolInformation(AsterResponse):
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
    rules: SymbolRules = Field(validation_alias="filters")

    @field_validator("rules", mode="before")
    @classmethod
    def parse_filters(cls, value: object) -> object:
        match value:
            case [*rows]:
                filters: dict[str, object] = {}
                for row in rows:
                    match row:
                        case {"filterType": str(name)} if name and name not in filters:
                            filters[name] = row
                        case _:
                            raise ValueError("Expected named, unique trading filters")
                return filters
            case _:
                return value

    @property
    def is_non_crypto(self) -> bool:
        return self.symbol_type == 1 or bool({"STOCK", "ETF", "Commodities"}.intersection(self.underlying_sub_types))


class ExchangeInformation(AsterResponse):
    symbols: tuple[SymbolInformation, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_symbols(self) -> Self:
        if len({item.symbol for item in self.symbols}) != len(self.symbols):
            raise ValueError("Aster returned duplicate symbol listings")
        return self

    def get_symbol(self, *, symbol: str) -> SymbolInformation:
        symbol = normalize_symbol(symbol)
        for contract in self.symbols:
            if contract.symbol == symbol:
                return contract
        raise ValueError("The symbol is missing from Aster's futures listings")
