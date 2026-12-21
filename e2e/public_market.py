import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing

from aster_futures_api.client import open_aster_api_httpx_client
from aster_futures_api.configuration import AsterAPIConfiguration
from aster_futures_api.enums import AsterKlineInterval
from aster_futures_api.market.models import (
    AsterAggregateTradesQuery,
    AsterDepthQuery,
    AsterFundingRatesQuery,
    AsterKlinesQuery,
    AsterMarkPriceKlinesQuery,
)
from aster_futures_api.service import AsterAPI
from aster_futures_api.streams.service import AsterStreamsAPI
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
        open_aster_api_httpx_client(configuration=AsterAPIConfiguration()) as client,
        aclosing(AsterStreamsAPI()) as streams,
    ):
        api = AsterAPI(httpx_client=client)
        market = api.market
        now = (await market.fetch_server_time()).server_time_milliseconds
        async with asyncio.TaskGroup() as group:
            price = group.create_task(market.fetch_price(symbol=" btcusdt "))
            mark = group.create_task(market.fetch_mark(symbol=symbol))
            book = group.create_task(market.fetch_book(symbol=symbol))
            depth = group.create_task(market.fetch_order_book_depth(query=AsterDepthQuery(symbol=symbol, limit=5)))
            directory = group.create_task(market.fetch_exchange_information())
            trades = group.create_task(
                market.fetch_aggregate_trades(
                    query=AsterAggregateTradesQuery(
                        symbol=symbol, start_time_milliseconds=now - 60_000, end_time_milliseconds=now, limit=5
                    )
                )
            )
            rates = group.create_task(
                market.fetch_funding_rates(
                    query=AsterFundingRatesQuery(symbol=symbol, start_time_milliseconds=now - 86_400_000, limit=3)
                )
            )
            bars = group.create_task(
                market.fetch_klines(
                    query=AsterKlinesQuery(
                        symbol=symbol, interval=AsterKlineInterval.MINUTE, end_time_milliseconds=now, limit=5
                    )
                )
            )
            marks = group.create_task(
                market.fetch_mark_price_klines(
                    query=AsterMarkPriceKlinesQuery(
                        symbol=symbol,
                        interval=AsterKlineInterval.HOUR,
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
            query=AsterAggregateTradesQuery(symbol=symbol, aggregate_id=next_id, limit=2)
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
