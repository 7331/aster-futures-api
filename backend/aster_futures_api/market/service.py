from collections.abc import AsyncGenerator
from contextlib import aclosing

from aster_futures_api.configuration import LISTING_LIFETIME_SECONDS
from aster_futures_api.infrastructure.aster_api.schemas import (
    AsterInputError,
    KlineInterval,
    normalize_symbol,
)
from aster_futures_api.infrastructure.aster_api.snapshot import Snapshot
from aster_futures_api.infrastructure.aster_market.client import MarketClient
from aster_futures_api.infrastructure.aster_market.schemas import (
    AggregateTrade,
    BookTicker,
    ExchangeInformation,
    FundingRate,
    Kline,
    MarkPriceIndex,
    OrderBookDepth,
    SymbolInformation,
    SymbolRules,
    TickerPrice,
)
from aster_futures_api.infrastructure.aster_streams.client import AsterStreams
from aster_futures_api.infrastructure.aster_streams.schemas import MarkPriceUpdate


class MarketService:
    def __init__(self, *, client: MarketClient, streams: AsterStreams) -> None:
        self.client = client
        self.limits = client.transport.limits
        self.streams = streams
        self.listings = Snapshot(load=client.load_exchange_information, lifetime_seconds=LISTING_LIFETIME_SECONDS)

    async def get_server_time_milliseconds(self) -> int:
        return await self.client.get_server_time_milliseconds()

    async def get_exchange_information(self) -> ExchangeInformation:
        return await self.listings.get_value()

    async def refresh_exchange_information(self) -> ExchangeInformation:
        self.listings.invalidate()
        return await self.get_exchange_information()

    async def get_symbol(self, symbol: str) -> SymbolInformation:
        symbol = normalize_symbol(symbol)
        directory = await self.get_exchange_information()
        for item in directory.symbols:
            if item.symbol == symbol:
                return item
        raise AsterInputError("The symbol is missing from Aster's futures listings")

    async def get_symbol_rules(self, symbol: str) -> SymbolRules:
        return (await self.get_symbol(symbol)).rules

    async def get_price(self, symbol: str) -> TickerPrice:
        return await self.client.get_price(normalize_symbol(symbol))

    async def get_mark(self, symbol: str) -> MarkPriceIndex:
        return await self.client.get_mark(normalize_symbol(symbol))

    async def get_book(self, symbol: str) -> BookTicker:
        return await self.client.get_book(normalize_symbol(symbol))

    @staticmethod
    def check_range(limit: int, *, start_time_milliseconds: int = 0, end_time_milliseconds: int | None = None) -> None:
        if limit <= 0 or start_time_milliseconds < 0:
            raise AsterInputError("Expected a positive limit and a nonnegative start time")
        if end_time_milliseconds is not None and end_time_milliseconds < start_time_milliseconds:
            raise AsterInputError("Expected a nonnegative, ordered time range")

    async def get_order_book_depth(self, symbol: str, *, limit: int) -> OrderBookDepth:
        self.check_range(limit)
        return await self.client.get_order_book_depth(normalize_symbol(symbol), limit=limit)

    async def list_aggregate_trades(
        self, symbol: str, *, start_time_milliseconds: int, end_time_milliseconds: int, limit: int
    ) -> list[AggregateTrade]:
        self.check_range(
            limit, start_time_milliseconds=start_time_milliseconds, end_time_milliseconds=end_time_milliseconds
        )
        return await self.client.list_aggregate_trades(
            normalize_symbol(symbol),
            start_time_milliseconds=start_time_milliseconds,
            end_time_milliseconds=end_time_milliseconds,
            limit=limit,
        )

    async def list_aggregate_trades_from_id(
        self, symbol: str, *, aggregate_id: int, limit: int
    ) -> list[AggregateTrade]:
        self.check_range(limit)
        if aggregate_id < 0:
            raise AsterInputError("Expected a nonnegative aggregate trade ID")
        return await self.client.list_aggregate_trades_from_id(
            normalize_symbol(symbol), aggregate_id=aggregate_id, limit=limit
        )

    async def list_funding_rates(self, symbol: str, *, start_time_milliseconds: int, limit: int) -> list[FundingRate]:
        self.check_range(limit, start_time_milliseconds=start_time_milliseconds)
        return await self.client.list_funding_rates(
            normalize_symbol(symbol), start_time_milliseconds=start_time_milliseconds, limit=limit
        )

    async def list_klines(
        self, symbol: str, *, interval: KlineInterval, end_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        self.check_range(limit, end_time_milliseconds=end_time_milliseconds)
        return await self.client.list_klines(
            normalize_symbol(symbol), interval=interval, end_time_milliseconds=end_time_milliseconds, limit=limit
        )

    async def list_mark_price_klines(
        self, symbol: str, *, interval: KlineInterval, start_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        self.check_range(limit, start_time_milliseconds=start_time_milliseconds)
        return await self.client.list_mark_price_klines(
            normalize_symbol(symbol), interval=interval, start_time_milliseconds=start_time_milliseconds, limit=limit
        )

    async def stream_mark_price(self, symbol: str) -> AsyncGenerator[MarkPriceUpdate]:
        contract = await self.get_mark(symbol)
        async with aclosing(self.streams.stream_mark_price(contract.symbol)) as updates:
            async for update in updates:
                yield update
