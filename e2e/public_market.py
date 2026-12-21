import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from decimal import Decimal

from aster_futures_api import KlineInterval, open_aster
import structlog
import uvloop

log = structlog.get_logger(__name__)


async def read_update[Update](updates: AsyncGenerator[Update]) -> Update:
    async with aclosing(updates):
        return await anext(updates)


async def read_market() -> None:
    symbol = "BTCUSDT"
    async with asyncio.timeout(60), open_aster() as market:
        now = await market.get_server_time_milliseconds()
        async with asyncio.TaskGroup() as group:
            price = group.create_task(market.get_price(" btcusdt "))
            mark = group.create_task(market.get_mark(symbol))
            book = group.create_task(market.get_book(symbol))
            depth = group.create_task(market.get_order_book_depth(symbol, limit=5))
            listing = group.create_task(market.get_symbol(symbol))
            trades = group.create_task(
                market.list_aggregate_trades(
                    symbol, start_time_milliseconds=now - 60_000, end_time_milliseconds=now, limit=5
                )
            )
            rates = group.create_task(
                market.list_funding_rates(symbol, start_time_milliseconds=now - 86_400_000, limit=3)
            )
            bars = group.create_task(
                market.list_klines(symbol, interval=KlineInterval.MINUTE, end_time_milliseconds=now, limit=5)
            )
            marks = group.create_task(
                market.list_mark_price_klines(
                    symbol, interval=KlineInterval.HOUR, start_time_milliseconds=now - 7_200_000, limit=2
                )
            )
        if {price.result().symbol, mark.result().symbol, book.result().symbol, listing.result().symbol} != {symbol}:
            raise RuntimeError("Unexpected contract")
        if book.result().bid_price > book.result().ask_price or not depth.result().bids or not depth.result().asks:
            raise RuntimeError("Empty or crossed book")
        if not trades.result() or not rates.result() or not bars.result() or not marks.result():
            raise RuntimeError("Expected recent trades, funding and bars")
        next_id = trades.result()[-1].aggregate_id + 1
        page = await market.list_aggregate_trades_from_id(symbol, aggregate_id=next_id, limit=2)
        if page and page[0].aggregate_id < next_id:
            raise RuntimeError("Unexpected trade pagination")
        if listing.result().rules.floor_price(price.result().price) != price.result().price:
            raise RuntimeError("Price does not match the listed tick")
        async with asyncio.TaskGroup() as group:
            update = group.create_task(read_update(market.stream_mark_price(symbol)))
            batch = group.create_task(read_update(market.streams.stream_mark_price_batches()))
            ticker = group.create_task(read_update(market.streams.stream_book_tickers()))
            candle = group.create_task(read_update(market.streams.stream_minute_klines((symbol,))))
        if update.result().symbol != symbol or not batch.result() or candle.result().kline.symbol != symbol:
            raise RuntimeError("Unexpected stream contract")
        if not isinstance(ticker.result().ask_price, Decimal) or not isinstance(candle.result().kline.close, Decimal):
            raise TypeError("Expected decimal prices")
        log.info(
            "public_market_verified",
            symbol=symbol,
            event_time=update.result().event_time_milliseconds,
            batch_size=len(batch.result()),
            contracts=len((await market.get_exchange_information()).symbols),
        )


if __name__ == "__main__":
    uvloop.run(read_market())
