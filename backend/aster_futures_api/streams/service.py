from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from typing import Annotated

from pydantic import Field, TypeAdapter

from aster_futures_api.configuration import AsterStreamConfiguration
from aster_futures_api.models import AsterSymbol, normalize_symbol
from aster_futures_api.streams.client import AsterStreamClient, AsterSubscription
from aster_futures_api.streams.models import (
    AsterBookTickerUpdate,
    AsterKlineEvent,
    AsterKlineMessage,
    AsterLiquidationEvent,
    AsterMarkBatch,
    AsterMarkMessage,
    AsterMarkPriceUpdate,
    AsterStreamEvent,
    AsterStreamMessage,
)


class AsterStreamsAPI:
    def __init__(
        self,
        *,
        configuration: AsterStreamConfiguration | None = None,
        on_event: Callable[[AsterStreamEvent], None] | None = None,
    ) -> None:
        self.configuration = configuration or AsterStreamConfiguration()
        self.client = AsterStreamClient(configuration=self.configuration, on_event=on_event)

    async def aclose(self) -> None:
        await self.client.aclose()

    def stream_mark_price(self, *, symbol: str) -> AsyncGenerator[AsterMarkPriceUpdate]:
        channel = f"{normalize_symbol(symbol).lower()}@markPrice@1s"
        subscription = AsterSubscription(
            client=self.client, channels=(channel,), label="mark", idle_seconds=self.configuration.mark_timeout_seconds
        )
        return subscription.stream_updates(message_type=AsterMarkMessage, select=subscription.select_recent)

    def stream_mark_price_batches(self) -> AsyncGenerator[tuple[AsterMarkPriceUpdate, ...]]:
        subscription = AsterSubscription(
            client=self.client,
            channels=("!markPrice@arr@1s",),
            label="mark",
            idle_seconds=self.configuration.mark_timeout_seconds,
        )
        return subscription.stream_updates(
            message_type=AsterStreamMessage[AsterMarkBatch], select=subscription.select_marks
        )

    async def stream_mark_prices(self) -> AsyncGenerator[AsterMarkPriceUpdate]:
        async with aclosing(self.stream_mark_price_batches()) as batches:
            async for updates in batches:
                for update in updates:
                    if self.client.closed.is_set():
                        return
                    yield update

    def stream_book_tickers(self) -> AsyncGenerator[AsterBookTickerUpdate]:
        subscription = AsterSubscription(
            client=self.client,
            channels=("!bookTicker",),
            label="book_ticker",
            idle_seconds=self.configuration.book_timeout_seconds,
        )
        return subscription.stream_updates(
            message_type=AsterStreamMessage[AsterBookTickerUpdate], select=subscription.select_recent
        )

    def stream_liquidations(self) -> AsyncGenerator[AsterLiquidationEvent]:
        subscription = AsterSubscription(
            client=self.client, channels=("!forceOrder@arr",), label="liquidation", idle_seconds=None
        )
        return subscription.stream_updates(
            message_type=AsterStreamMessage[AsterLiquidationEvent], select=lambda event: event
        )

    def stream_minute_klines(self, *, symbols: Sequence[str]) -> AsyncGenerator[AsterKlineEvent]:
        contracts = TypeAdapter(Annotated[tuple[AsterSymbol, ...], Field(min_length=1)]).validate_python(symbols)
        channels = tuple(dict.fromkeys(f"{symbol.lower()}@kline_1m" for symbol in contracts))
        subscription = AsterSubscription(
            client=self.client, channels=channels, label="kline", idle_seconds=self.configuration.kline_timeout_seconds
        )
        return subscription.stream_updates(message_type=AsterKlineMessage, select=subscription.select_recent)
