from typing import Final

from pydantic import TypeAdapter

from aster_futures_api.infrastructure.aster_api.schemas import (
    AsterResponseError,
    KlineInterval,
)
from aster_futures_api.infrastructure.aster_api.transport import AsterTransport
from aster_futures_api.infrastructure.aster_market.schemas import (
    AggregateTrade,
    BookTicker,
    ExchangeInformation,
    FundingRate,
    Kline,
    MarketQuote,
    MarkPriceIndex,
    OrderBookDepth,
    TickerPrice,
)

AGGREGATE_TRADES: Final = TypeAdapter(list[AggregateTrade])
FUNDING_RATES: Final = TypeAdapter(list[FundingRate])


class MarketClient:
    def __init__(self, *, transport: AsterTransport) -> None:
        self.transport = transport

    async def load_exchange_information(self) -> ExchangeInformation:
        return await self.transport.get_public(
            "/fapi/v3/exchangeInfo", parameters={}, parse=ExchangeInformation.model_validate_json
        )

    async def get_server_time_milliseconds(self) -> int:
        return await self.transport.get_server_time_milliseconds()

    async def get_price(self, symbol: str) -> TickerPrice:
        return await self.get_quote(symbol, path="/fapi/v3/ticker/price", model=TickerPrice)

    async def get_mark(self, symbol: str) -> MarkPriceIndex:
        return await self.get_quote(symbol, path="/fapi/v3/premiumIndex", model=MarkPriceIndex)

    async def get_book(self, symbol: str) -> BookTicker:
        return await self.get_quote(symbol, path="/fapi/v3/ticker/bookTicker", model=BookTicker)

    async def get_quote[Quote: MarketQuote](self, symbol: str, *, path: str, model: type[Quote]) -> Quote:
        quote = await self.transport.get_public(path, parameters={"symbol": symbol}, parse=model.model_validate_json)
        if quote.symbol != symbol:
            raise AsterResponseError("The quote belongs to a different symbol")
        return quote

    async def get_order_book_depth(self, symbol: str, *, limit: int) -> OrderBookDepth:
        return await self.transport.get_public(
            "/fapi/v3/depth",
            parameters={"symbol": symbol, "limit": str(limit)},
            parse=OrderBookDepth.model_validate_json,
        )

    async def list_aggregate_trades(
        self, symbol: str, *, start_time_milliseconds: int, end_time_milliseconds: int, limit: int
    ) -> list[AggregateTrade]:
        return await self.transport.get_public(
            "/fapi/v3/aggTrades",
            parameters={
                "symbol": symbol,
                "startTime": str(start_time_milliseconds),
                "endTime": str(end_time_milliseconds),
                "limit": str(limit),
            },
            parse=AGGREGATE_TRADES.validate_json,
        )

    async def list_aggregate_trades_from_id(
        self, symbol: str, *, aggregate_id: int, limit: int
    ) -> list[AggregateTrade]:
        return await self.transport.get_public(
            "/fapi/v3/aggTrades",
            parameters={"symbol": symbol, "fromId": str(aggregate_id), "limit": str(limit)},
            parse=AGGREGATE_TRADES.validate_json,
        )

    async def list_funding_rates(self, symbol: str, *, start_time_milliseconds: int, limit: int) -> list[FundingRate]:
        rates = await self.transport.get_public(
            "/fapi/v3/fundingRate",
            parse=FUNDING_RATES.validate_json,
            parameters={"symbol": symbol, "startTime": str(start_time_milliseconds), "limit": str(limit)},
        )
        if any(rate.symbol != symbol for rate in rates):
            raise AsterResponseError("Funding rates belong to another symbol")
        return rates

    async def list_klines(
        self, symbol: str, *, interval: KlineInterval, end_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        return await self.transport.get_public(
            "/fapi/v3/klines",
            parse=Kline.parse_rows,
            parameters={
                "symbol": symbol,
                "interval": interval.value,
                "endTime": str(end_time_milliseconds),
                "limit": str(limit),
            },
        )

    async def list_mark_price_klines(
        self, symbol: str, *, interval: KlineInterval, start_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        return await self.transport.get_public(
            "/fapi/v3/markPriceKlines",
            parse=Kline.parse_rows,
            parameters={
                "symbol": symbol,
                "interval": interval.value,
                "startTime": str(start_time_milliseconds),
                "limit": str(limit),
            },
        )
