from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from math import isfinite

from aster_futures_api.client import AsterMarketClient
from aster_futures_api.configuration import ASTER_FUTURES_URL, ASTER_STREAM_URL
from aster_futures_api.schemas import (
    BookTicker,
    BookTickerUpdate,
    KlineEvent,
    LiquidationEvent,
    MarkPriceIndex,
    MarkPriceUpdate,
    TickerPrice,
)
from aster_futures_api.websocket import AsterStreams, StreamEvent


class InvalidSymbolError(ValueError):
    pass


class AsterService:
    def __init__(self, *, client: AsterMarketClient, streams: AsterStreams) -> None:
        self._client = client
        self._streams = streams

    @staticmethod
    def normalize_symbol(symbol: str) -> str:
        normalized = symbol.strip().upper()
        if not normalized or any(character.isspace() for character in normalized):
            raise InvalidSymbolError("Expected one futures symbol such as BTCUSDT")
        return normalized

    async def get_price(self, symbol: str) -> TickerPrice:
        return await self._client.ticker_price(symbol=self.normalize_symbol(symbol))

    async def get_mark(self, symbol: str) -> MarkPriceIndex:
        return await self._client.mark_price_index(symbol=self.normalize_symbol(symbol))

    async def get_book(self, symbol: str) -> BookTicker:
        return await self._client.book_ticker(symbol=self.normalize_symbol(symbol))

    def stream_mark_prices(self) -> AsyncGenerator[MarkPriceUpdate]:
        return self._streams.stream_mark_prices()

    def stream_mark_price_batches(self) -> AsyncGenerator[list[MarkPriceUpdate]]:
        return self._streams.stream_mark_price_batches()

    def stream_book_tickers(self) -> AsyncGenerator[BookTickerUpdate]:
        return self._streams.stream_book_tickers()

    def stream_liquidations(self) -> AsyncGenerator[LiquidationEvent]:
        return self._streams.stream_liquidations()

    def stream_minute_klines(self, symbols: Sequence[str]) -> AsyncGenerator[KlineEvent]:
        return self._streams.stream_minute_klines(symbols)


@asynccontextmanager
async def open_aster(
    *,
    timeout_seconds: float = 15.0,
    base_url: str = ASTER_FUTURES_URL,
    stream_url: str = ASTER_STREAM_URL,
    on_stream_event: Callable[[StreamEvent], None] | None = None,
) -> AsyncGenerator[AsterService]:
    if not isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("Expected a positive, finite timeout in seconds")
    client = AsterMarketClient(base_url=base_url, timeout_seconds=timeout_seconds)
    streams = AsterStreams(stream_url=stream_url, on_event=on_stream_event)
    try:
        yield AsterService(client=client, streams=streams)
    finally:
        try:
            await streams.close()
        finally:
            await client.close()
