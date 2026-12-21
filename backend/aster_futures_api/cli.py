from typing import Final

import typer

lazy from aster_futures_api.lifespan.command import print_marks, print_quote, run_operation

COMMAND_LINE: Final = typer.Typer(
    name="aster",
    help="Read public Aster futures data as JSON. Use a full symbol such as BTCUSDT.",
    no_args_is_help=True,
    add_completion=False,
)


@COMMAND_LINE.command("price", help="Get the last traded price.")
def run_price_command(symbol: str) -> None:
    run_operation(print_quote(lambda market: market.get_price(symbol)))


@COMMAND_LINE.command("mark", help="Get the mark price, index price and funding details.")
def run_mark_command(symbol: str) -> None:
    run_operation(print_quote(lambda market: market.get_mark(symbol)))


@COMMAND_LINE.command("book", help="Get the best bid and ask with quantities.")
def run_book_command(symbol: str) -> None:
    run_operation(print_quote(lambda market: market.get_book(symbol)))


@COMMAND_LINE.command("stream", help="Follow one symbol's live mark price as JSON lines until Ctrl+C.")
def run_stream_command(symbol: str) -> None:
    run_operation(print_marks(symbol))


def run_command_line() -> None:
    COMMAND_LINE()
