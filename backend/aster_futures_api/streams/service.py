from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from typing import Annotated

from pydantic import Field, JsonValue, TypeAdapter

from aster_futures_api.models import Symbol
from aster_futures_api.streams.client import StreamClient, Subscription
from aster_futures_api.streams.models import (
    BookTickerUpdate,
    KlineEvent,
    LiquidationEvent,
    MarkPriceUpdate,
    StreamEvent,
    StreamMessage,
    StreamSettings,
)


class StreamsAPI:
    def __init__(
        self,
        *,
        configuration: StreamSettings | None = None,
        on_event: Callable[[StreamEvent], None] | None = None,
    ) -> None:
        self.configuration = configuration or StreamSettings()
        self.client = StreamClient(configuration=self.configuration, on_event=on_event)

    async def aclose(self) -> None:
        await self.client.aclose()

    def stream_mark_price(self, *, symbol: str) -> AsyncGenerator[MarkPriceUpdate]:
        contract = TypeAdapter(Symbol).validate_python(symbol)
        channel = f"{contract.lower()}@markPrice@1s"
        subscription = Subscription(
            client=self.client, channels=(channel,), label="mark", idle_seconds=self.configuration.mark_timeout_seconds
        )
        return subscription.stream_updates(
            message_type=StreamMessage[MarkPriceUpdate], select=subscription.select_recent
        )

    def stream_mark_price_batches(self) -> AsyncGenerator[tuple[MarkPriceUpdate, ...]]:
        subscription = Subscription(
            client=self.client,
            channels=("!markPrice@arr@1s",),
            label="mark",
            idle_seconds=self.configuration.mark_timeout_seconds,
        )
        return subscription.stream_updates(
            message_type=StreamMessage[tuple[JsonValue, ...]], select=subscription.select_marks
        )

    async def stream_mark_prices(self) -> AsyncGenerator[MarkPriceUpdate]:
        async with aclosing(self.stream_mark_price_batches()) as batches:
            async for updates in batches:
                for update in updates:
                    if self.client.closed.is_set():
                        return
                    yield update

    def stream_book_tickers(self) -> AsyncGenerator[BookTickerUpdate]:
        subscription = Subscription(
            client=self.client,
            channels=("!bookTicker",),
            label="book_ticker",
            idle_seconds=self.configuration.book_timeout_seconds,
        )
        return subscription.stream_updates(
            message_type=StreamMessage[BookTickerUpdate], select=subscription.select_recent
        )

    def stream_liquidations(self) -> AsyncGenerator[LiquidationEvent]:
        subscription = Subscription(
            client=self.client, channels=("!forceOrder@arr",), label="liquidation", idle_seconds=None
        )
        return subscription.stream_updates(message_type=StreamMessage[LiquidationEvent], select=lambda event: event)

    def stream_minute_klines(self, *, symbols: Sequence[str]) -> AsyncGenerator[KlineEvent]:
        contracts = TypeAdapter(Annotated[tuple[Symbol, ...], Field(min_length=1)]).validate_python(symbols)
        channels = tuple(dict.fromkeys(f"{symbol.lower()}@kline_1m" for symbol in contracts))
        subscription = Subscription(
            client=self.client, channels=channels, label="kline", idle_seconds=self.configuration.kline_timeout_seconds
        )
        return subscription.stream_updates(message_type=StreamMessage[KlineEvent], select=subscription.select_recent)
