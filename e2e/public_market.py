import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from decimal import Decimal

from aster_futures_api.client import open_httpx_client
from aster_futures_api.enums import KlineInterval
from aster_futures_api.market.models import (
    AggregateTradesFromIdQuery,
    AggregateTradesQuery,
    FundingRatesQuery,
    KlinesQuery,
    MarkPriceKlinesQuery,
    OrderBookDepthQuery,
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
        server_time_milliseconds = await market.fetch_server_time()
        async with asyncio.TaskGroup() as group:
            price_ticker = group.create_task(market.fetch_price(symbol=symbol))
            mark_price = group.create_task(market.fetch_mark_price(symbol=symbol))
            book_ticker = group.create_task(market.fetch_book_ticker(symbol=symbol))
            order_book = group.create_task(
                market.fetch_order_book_depth(query=OrderBookDepthQuery(symbol=symbol, limit=5))
            )
            exchange_information = group.create_task(market.fetch_exchange_information())
            aggregate_trades = group.create_task(
                market.fetch_aggregate_trades(
                    query=AggregateTradesQuery(
                        symbol=symbol,
                        start_time_milliseconds=server_time_milliseconds - 60_000,
                        end_time_milliseconds=server_time_milliseconds,
                        limit=5,
                    )
                )
            )
            funding_rates = group.create_task(
                market.fetch_funding_rates(
                    query=FundingRatesQuery(
                        symbol=symbol, start_time_milliseconds=server_time_milliseconds - 86_400_000, limit=3
                    )
                )
            )
            klines = group.create_task(
                market.fetch_klines(
                    query=KlinesQuery(
                        symbol=symbol,
                        interval=KlineInterval.MINUTE,
                        end_time_milliseconds=server_time_milliseconds,
                        limit=5,
                    )
                )
            )
            mark_price_klines = group.create_task(
                market.fetch_mark_price_klines(
                    query=MarkPriceKlinesQuery(
                        symbol=symbol,
                        interval=KlineInterval.HOUR,
                        start_time_milliseconds=server_time_milliseconds - 7_200_000,
                        limit=2,
                    )
                )
            )
        listing = next(item for item in exchange_information.result().symbols if item.symbol == symbol)
        market_symbols = {
            price_ticker.result().symbol,
            mark_price.result().symbol,
            book_ticker.result().symbol,
            listing.symbol,
        }
        if market_symbols != {symbol}:
            raise RuntimeError("Unexpected contract")
        if (
            book_ticker.result().bid_price > book_ticker.result().ask_price
            or not order_book.result().bids
            or not order_book.result().asks
        ):
            raise RuntimeError("Empty or crossed book")
        if (
            not aggregate_trades.result()
            or not funding_rates.result()
            or not klines.result()
            or not mark_price_klines.result()
        ):
            raise RuntimeError("Expected recent trades, funding and bars")
        next_aggregate_trade_id = aggregate_trades.result()[-1].aggregate_trade_id + 1
        next_aggregate_trades = await market.fetch_aggregate_trades(
            query=AggregateTradesFromIdQuery(symbol=symbol, from_aggregate_trade_id=next_aggregate_trade_id, limit=2)
        )
        if next_aggregate_trades and next_aggregate_trades[0].aggregate_trade_id < next_aggregate_trade_id:
            raise RuntimeError("Unexpected trade pagination")
        tick_size = Decimal(
            str(next(row["tickSize"] for row in listing.filters if row["filterType"] == "PRICE_FILTER"))
        )
        if tick_size <= 0 or price_ticker.result().price % tick_size:
            raise RuntimeError("Price does not match the listed tick")
        async with asyncio.TaskGroup() as group:
            mark_price_update = group.create_task(read_update(streams.stream_mark_price(symbol=symbol)))
            mark_price_batch = group.create_task(read_update(streams.stream_mark_price_batches()))
            book_ticker_update = group.create_task(read_update(streams.stream_book_tickers()))
            kline_event = group.create_task(read_update(streams.stream_minute_klines(symbols=(symbol,))))
        if (
            mark_price_update.result().symbol != symbol
            or not mark_price_batch.result()
            or kline_event.result().kline.symbol != symbol
        ):
            raise RuntimeError("Unexpected stream contract")
        if not book_ticker_update.result().ask_price.is_finite() or not kline_event.result().kline.close.is_finite():
            raise ValueError("Expected finite decimal prices from both streams")
        log.info(
            "public_market_verified",
            symbol=symbol,
            event_time=mark_price_update.result().event_time_milliseconds,
            batch_size=len(mark_price_batch.result()),
            contracts=len(exchange_information.result().symbols),
        )


if __name__ == "__main__":
    uvloop.run(read_market())
