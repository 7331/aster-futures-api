import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing

from aster_futures_api.client import open_httpx_client
from aster_futures_api.enums import KlineInterval
from aster_futures_api.market.models import (
    AggregateTradesPage,
    AggregateTradesQuery,
    DepthQuery,
    FundingRatesQuery,
    KlinesQuery,
    MarkPriceKlinesQuery,
)
from aster_futures_api.market.service import MarketAPI
from aster_futures_api.streams.service import StreamsAPI
import structlog
import uvloop

log = structlog.get_logger(__name__)


async def read_update[Update](updates: AsyncGenerator[Update]) -> Update:
    async with aclosing(updates):
        return await anext(updates)


async def read_market() -> None:
    symbol = "BTCUSDT"
    async with (
        asyncio.timeout(60),
        open_httpx_client() as client,
        aclosing(StreamsAPI()) as streams,
    ):
        market = MarketAPI(httpx_client=client)
        now = await market.fetch_server_time()
        async with asyncio.TaskGroup() as group:
            price = group.create_task(market.fetch_price(symbol=" btcusdt "))
            mark = group.create_task(market.fetch_mark(symbol=symbol))
            book = group.create_task(market.fetch_book(symbol=symbol))
            depth = group.create_task(market.fetch_order_book_depth(query=DepthQuery(symbol=symbol, limit=5)))
            directory = group.create_task(market.fetch_exchange_information())
            trades = group.create_task(
                market.fetch_aggregate_trades(
                    query=AggregateTradesQuery(
                        symbol=symbol, start_time_milliseconds=now - 60_000, end_time_milliseconds=now, limit=5
                    )
                )
            )
            rates = group.create_task(
                market.fetch_funding_rates(
                    query=FundingRatesQuery(symbol=symbol, start_time_milliseconds=now - 86_400_000, limit=3)
                )
            )
            bars = group.create_task(
                market.fetch_klines(
                    query=KlinesQuery(symbol=symbol, interval=KlineInterval.MINUTE, end_time_milliseconds=now, limit=5)
                )
            )
            marks = group.create_task(
                market.fetch_mark_price_klines(
                    query=MarkPriceKlinesQuery(
                        symbol=symbol,
                        interval=KlineInterval.HOUR,
                        start_time_milliseconds=now - 7_200_000,
                        limit=2,
                    )
                )
            )
        listing = next(item for item in directory.result().symbols if item.symbol == symbol)
        if {price.result().symbol, mark.result().symbol, book.result().symbol, listing.symbol} != {symbol}:
            raise RuntimeError("Unexpected contract")
        if book.result().bid_price > book.result().ask_price or not depth.result().bids or not depth.result().asks:
            raise RuntimeError("Empty or crossed book")
        if not trades.result() or not rates.result() or not bars.result() or not marks.result():
            raise RuntimeError("Expected recent trades, funding and bars")
        next_id = trades.result()[-1].aggregate_id + 1
        page = await market.fetch_aggregate_trades(
            query=AggregateTradesPage(symbol=symbol, aggregate_id=next_id, limit=2)
        )
        if page and page[0].aggregate_id < next_id:
            raise RuntimeError("Unexpected trade pagination")
        tick = next(row.tick_size for row in listing.filters if row.filter_type == "PRICE_FILTER")
        if tick is None or tick <= 0 or price.result().price % tick:
            raise RuntimeError("Price does not match the listed tick")
        async with asyncio.TaskGroup() as group:
            update = group.create_task(read_update(streams.stream_mark_price(symbol=symbol)))
            batch = group.create_task(read_update(streams.stream_mark_price_batches()))
            ticker = group.create_task(read_update(streams.stream_book_tickers()))
            candle = group.create_task(read_update(streams.stream_minute_klines(symbols=(symbol,))))
        if update.result().symbol != symbol or not batch.result() or candle.result().kline.symbol != symbol:
            raise RuntimeError("Unexpected stream contract")
        if not ticker.result().ask_price.is_finite() or not candle.result().kline.close.is_finite():
            raise ValueError("Expected finite decimal prices from both streams")
        log.info(
            "public_market_verified",
            symbol=symbol,
            event_time=update.result().event_time_milliseconds,
            batch_size=len(batch.result()),
            contracts=len(directory.result().symbols),
        )


if __name__ == "__main__":
    uvloop.run(read_market())
