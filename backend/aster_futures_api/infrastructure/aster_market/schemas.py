from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Final, Self, override

from pydantic import (
    AliasPath,
    ConfigDict,
    Field,
    JsonValue,
    NonNegativeInt,
    PositiveInt,
    StrictBool,
    StrictInt,
    TypeAdapter,
    field_validator,
    model_validator,
)

from aster_futures_api.infrastructure.aster_api.schemas import (
    AsterInputError,
    AsterModel,
    NonNegativeAmount,
    PositiveAmount,
)


class MarketQuote(AsterModel):
    symbol: str = Field(min_length=1)
    time_milliseconds: PositiveInt = Field(alias="time")


class TickerPrice(MarketQuote):
    price: PositiveAmount


class MarkPriceIndex(MarketQuote):
    mark_price: PositiveAmount = Field(alias="markPrice")
    index_price: NonNegativeAmount = Field(alias="indexPrice")
    last_funding_rate: Decimal | None = Field(default=None, alias="lastFundingRate")
    next_funding_time_milliseconds: NonNegativeInt = Field(alias="nextFundingTime")


class BookTicker(MarketQuote):
    bid_price: NonNegativeAmount = Field(alias="bidPrice")
    bid_quantity: NonNegativeAmount = Field(alias="bidQty")
    ask_price: NonNegativeAmount = Field(alias="askPrice")
    ask_quantity: NonNegativeAmount = Field(alias="askQty")


class OrderBookDepth(AsterModel):
    event_time_milliseconds: PositiveInt = Field(alias="E")
    transaction_time_milliseconds: PositiveInt = Field(alias="T")
    bids: tuple[tuple[PositiveAmount, NonNegativeAmount], ...]
    asks: tuple[tuple[PositiveAmount, NonNegativeAmount], ...]


class AggregateTrade(AsterModel):
    aggregate_id: NonNegativeInt = Field(alias="a")
    time_milliseconds: PositiveInt = Field(alias="T")
    price: PositiveAmount = Field(alias="p")
    quantity: PositiveAmount = Field(alias="q")
    buyer_is_maker: StrictBool = Field(alias="m")


class FundingRate(AsterModel):
    symbol: str = Field(min_length=1)
    funding_rate: Decimal = Field(alias="fundingRate")
    funding_time_milliseconds: PositiveInt = Field(alias="fundingTime")


type KlineRow = tuple[
    Annotated[StrictInt, Field(gt=0)],
    Decimal,
    Decimal,
    Decimal,
    Decimal,
    NonNegativeAmount,
    Annotated[StrictInt, Field(gt=0)],
    NonNegativeAmount,
    Annotated[StrictInt, Field(ge=0)],
    NonNegativeAmount,
    NonNegativeAmount,
    str,
]
KLINE_ROWS: Final = TypeAdapter(list[KlineRow])


class Kline(AsterModel):
    open_time_milliseconds: PositiveInt
    open: PositiveAmount
    high: PositiveAmount
    low: PositiveAmount
    close: PositiveAmount
    volume: NonNegativeAmount
    close_time_milliseconds: PositiveInt
    quote_volume: NonNegativeAmount
    trade_count: NonNegativeInt
    taker_buy_volume: NonNegativeAmount
    taker_buy_quote_volume: NonNegativeAmount

    @model_validator(mode="after")
    def validate_bar(self) -> Self:
        if self.close_time_milliseconds < self.open_time_milliseconds:
            raise ValueError("Kline closes before it opens")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Kline prices fall outside the high and low")
        return self

    @classmethod
    def parse_rows(cls, content: bytes) -> list[Self]:
        rows = KLINE_ROWS.validate_json(content)
        return [
            cls(
                open_time_milliseconds=start,
                open=opening,
                high=high,
                low=low,
                close=close,
                volume=volume,
                close_time_milliseconds=end,
                quote_volume=quote,
                trade_count=count,
                taker_buy_volume=buys,
                taker_buy_quote_volume=buy_quote,
            )
            for start, opening, high, low, close, volume, end, quote, count, buys, buy_quote, _ in rows
        ]


class LimitOrderSizing(AsterModel):
    model_config = ConfigDict(validate_by_name=True, revalidate_instances="subclass-instances")
    price_tick_size: PositiveAmount = Field(validation_alias=AliasPath("PRICE_FILTER", "tickSize"))
    quantity_step_size: PositiveAmount = Field(validation_alias=AliasPath("LOT_SIZE", "stepSize"))
    minimum_quantity: PositiveAmount = Field(validation_alias=AliasPath("LOT_SIZE", "minQty"))
    minimum_notional: NonNegativeAmount = Field(validation_alias=AliasPath("MIN_NOTIONAL", "notional"))
    buy_price_multiplier_up: PositiveAmount = Field(validation_alias=AliasPath("PERCENT_PRICE", "multiplierUp"))

    def floor_quantity(self, quantity: Decimal) -> Decimal:
        if not quantity.is_finite() or quantity < 0:
            raise AsterInputError("Expected a finite nonnegative quantity")
        return quantity // self.quantity_step_size * self.quantity_step_size

    def get_minimum_limit_quantity(self, *, price: Decimal) -> Decimal:
        if not price.is_finite() or price <= 0:
            raise AsterInputError("Expected a finite positive price")
        minimum = max(self.minimum_quantity, self.minimum_notional / price)
        steps = (minimum / self.quantity_step_size).to_integral_value(rounding=ROUND_CEILING)
        return steps * self.quantity_step_size

    def floor_quantity_for_notional(self, notional: Decimal, *, price: Decimal) -> Decimal:
        if not notional.is_finite() or notional <= 0 or not price.is_finite() or price <= 0:
            raise AsterInputError("Expected a finite positive notional and price")
        return notional // (price * self.quantity_step_size) * self.quantity_step_size

    def floor_price(self, price: Decimal) -> Decimal:
        if not price.is_finite() or price <= 0:
            raise AsterInputError("Expected a finite positive price")
        return price // self.price_tick_size * self.price_tick_size

    def get_buy_price_cap(self, mark_price: Decimal) -> Decimal:
        if not mark_price.is_finite() or mark_price <= 0:
            raise AsterInputError("Expected a finite positive mark price")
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
            raise AsterInputError("Expected a finite nonnegative market quantity")
        return quantity // self.market_quantity_step_size * self.market_quantity_step_size

    @override
    def get_buy_price_cap(self, mark_price: Decimal) -> Decimal:
        return min(self.floor_price(self.maximum_price), super().get_buy_price_cap(mark_price))


FILTER_ROWS: Final = TypeAdapter(tuple[dict[str, JsonValue], ...])
FILTER_NAME: Final = TypeAdapter(str)
NON_CRYPTO_SYMBOL_TYPE: Final = 1
NON_CRYPTO_SUBTYPES: Final = frozenset({"STOCK", "ETF", "Commodities"})


class SymbolInformation(AsterModel):
    symbol: str = Field(min_length=1)
    status: str
    contract_type: str = Field(alias="contractType")
    base_asset: str = Field(alias="baseAsset")
    quote_asset: str = Field(alias="quoteAsset")
    onboard_date_milliseconds: NonNegativeInt = Field(alias="onboardDate")
    symbol_type: int = Field(alias="symbolType")
    underlying_sub_types: tuple[str, ...] = Field(alias="underlyingSubType")
    tags: tuple[str, ...]
    channel: str
    rules: SymbolRules = Field(validation_alias="filters")

    @field_validator("rules", mode="before")
    @classmethod
    def parse_filters(cls, value: object) -> SymbolRules:
        filters: dict[str, dict[str, JsonValue]] = {}
        for row in FILTER_ROWS.validate_python(value):
            name = FILTER_NAME.validate_python(row.get("filterType"))
            if name in filters:
                raise ValueError("Duplicate trading filter")
            filters[name] = row
        return SymbolRules.model_validate(filters)

    @property
    def is_non_crypto(self) -> bool:
        return self.symbol_type == NON_CRYPTO_SYMBOL_TYPE or bool(
            NON_CRYPTO_SUBTYPES.intersection(self.underlying_sub_types)
        )


class ExchangeInformation(AsterModel):
    symbols: tuple[SymbolInformation, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_symbols(self) -> Self:
        if len({item.symbol for item in self.symbols}) != len(self.symbols):
            raise ValueError("Aster returned duplicate symbol listings")
        return self
