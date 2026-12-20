import asyncio
from contextlib import aclosing

import structlog

from aster_futures_api import open_aster

log = structlog.get_logger()


async def read_market() -> None:
    async with asyncio.timeout(60), open_aster() as service:
        price, mark, book = await asyncio.gather(
            service.get_price("btcusdt"), service.get_mark("BTCUSDT"), service.get_book("BTCUSDT")
        )
        if price.symbol != mark.symbol or mark.symbol != book.symbol or book.bid_price > book.ask_price:
            raise RuntimeError("Unexpected contract or crossed book")
        async with aclosing(service.stream_mark_prices()) as updates:
            async for update in updates:
                if update.symbol == mark.symbol:
                    log.info("public_market_verified", symbol=update.symbol, event_time=update.event_time_milliseconds)
                    return
    raise RuntimeError("Mark stream ended before the requested symbol arrived")


if __name__ == "__main__":
    asyncio.run(read_market())
