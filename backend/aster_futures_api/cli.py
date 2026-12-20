import asyncio
from collections.abc import Awaitable, Callable, Coroutine
import sys
from typing import Final

import structlog
import typer

from aster_futures_api.schemas import INVALID_SYMBOL_ERROR_CODE, AsterApiError, AsterRateLimitedError, MarketQuote
from aster_futures_api.service import AsterService, InvalidSymbolError, open_aster

command_line: Final = typer.Typer(
    name="aster",
    help="Read public Aster futures data as JSON. Use a full symbol such as BTCUSDT.",
    no_args_is_help=True,
    add_completion=False,
)


type QuoteOperation = Callable[[AsterService], Awaitable[MarketQuote]]


async def render_quote(operation: QuoteOperation) -> None:
    async with open_aster() as aster:
        quote = await operation(aster)
        typer.echo(quote.model_dump_json())


async def render_stream(symbol: str) -> None:
    async with open_aster() as aster:
        contract = await aster.get_mark(symbol)
        async for update in aster.stream_mark_prices():
            if update.symbol == contract.symbol:
                typer.echo(update.model_dump_json())


def run_operation(operation: Coroutine[object, object, None]) -> None:
    try:
        asyncio.run(operation)
    except InvalidSymbolError as error:
        raise typer.BadParameter(str(error), param_hint="SYMBOL") from error
    except AsterRateLimitedError as error:
        typer.echo(f"Aster rate limit reached. Retry after {error.retry_after_seconds:g} seconds.", err=True)
        raise typer.Exit(code=1) from error
    except AsterApiError as error:
        if error.error_code == INVALID_SYMBOL_ERROR_CODE:
            typer.echo("Unknown Aster futures symbol. Use a full symbol such as BTCUSDT.", err=True)
        elif error.error_code is not None:
            typer.echo(f"Aster rejected the request with code {error.error_code}.", err=True)
        elif error.status_code is not None:
            typer.echo(f"Aster returned HTTP {error.status_code} without a valid quote.", err=True)
        else:
            typer.echo("Could not read a quote from Aster.", err=True)
        raise typer.Exit(code=1) from error


@command_line.command("price", help="Get the last traded price.")
def run_price_command(symbol: str) -> None:
    run_operation(render_quote(lambda aster: aster.get_price(symbol)))


@command_line.command("mark", help="Get the mark price, index price and funding details.")
def run_mark_command(symbol: str) -> None:
    run_operation(render_quote(lambda aster: aster.get_mark(symbol)))


@command_line.command("book", help="Get the best bid and ask with quantities.")
def run_book_command(symbol: str) -> None:
    run_operation(render_quote(lambda aster: aster.get_book(symbol)))


@command_line.command("stream", help="Follow one symbol's live mark price as JSON lines until Ctrl+C.")
def run_stream_command(symbol: str) -> None:
    run_operation(render_stream(symbol))


def run_command_line() -> None:
    structlog.configure(
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        processors=[structlog.processors.add_log_level, structlog.processors.JSONRenderer()],
    )
    command_line()
