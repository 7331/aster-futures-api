from collections.abc import Awaitable, Callable, Coroutine
from contextlib import aclosing
import sys

import structlog
import typer
import uvloop

from aster_futures_api.infrastructure.aster_api.schemas import AsterApiError, AsterInputError, AsterRateLimitedError
from aster_futures_api.infrastructure.aster_market.schemas import MarketQuote
from aster_futures_api.lifespan.composition import open_aster
from aster_futures_api.market.service import MarketService


async def print_quote(operation: Callable[[MarketService], Awaitable[MarketQuote]]) -> None:
    async with open_aster() as market:
        quote = await operation(market)
        typer.echo(quote.model_dump_json())


async def print_marks(symbol: str) -> None:
    async with open_aster() as market, aclosing(market.stream_mark_price(symbol)) as updates:
        async for update in updates:
            typer.echo(update.model_dump_json())


def run_operation(operation: Coroutine[object, object, None]) -> None:
    structlog.configure(
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        processors=[structlog.processors.add_log_level, structlog.processors.JSONRenderer()],
    )
    try:
        uvloop.run(operation)
    except AsterInputError as error:
        raise typer.BadParameter(str(error), param_hint="SYMBOL") from error
    except AsterRateLimitedError as error:
        typer.echo(f"Aster rate limit reached. Retry after {error.retry_after_seconds:g} seconds.", err=True)
        raise typer.Exit(code=1) from error
    except AsterApiError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
