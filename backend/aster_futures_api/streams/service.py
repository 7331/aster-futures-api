from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing

from pydantic import TypeAdapter

from aster_futures_api.models import Symbol
from aster_futures_api.streams.client import StreamClient, Subscription
from aster_futures_api.streams.models import (
    BookTickerUpdate,
    KlineEvent,
    LiquidationEvent,
    MarkPriceUpdate,
    StreamEvent,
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
        symbol = TypeAdapter(Symbol).validate_python(symbol)
        channel = f"{symbol.lower()}@markPrice@1s"
        subscription = Subscription(
            client=self.client, channels=(channel,), label="mark", idle_seconds=self.configuration.mark_timeout_seconds
        )
        return subscription.stream_updates(MarkPriceUpdate.model_validate)

    def stream_mark_price_batches(self) -> AsyncGenerator[tuple[MarkPriceUpdate, ...]]:
        subscription = Subscription(
            client=self.client,
            channels=("!markPrice@arr@1s",),
            label="mark",
            idle_seconds=self.configuration.mark_timeout_seconds,
        )
        return subscription.stream_updates(subscription.select_marks)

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
        return subscription.stream_updates(BookTickerUpdate.model_validate)

    def stream_liquidations(self) -> AsyncGenerator[LiquidationEvent]:
        subscription = Subscription(client=self.client, channels=("!forceOrder@arr",), label="liquidation")
        return subscription.stream_updates(LiquidationEvent.model_validate)

    def stream_minute_klines(self, *, symbols: Sequence[str]) -> AsyncGenerator[KlineEvent]:
        symbols = TypeAdapter(list[Symbol]).validate_python(symbols)
        if not symbols:
            raise ValueError("A minute candle subscription needs at least one symbol")
        channels = tuple(dict.fromkeys(f"{symbol.lower()}@kline_1m" for symbol in symbols))
        subscription = Subscription(
            client=self.client, channels=channels, label="kline", idle_seconds=self.configuration.kline_timeout_seconds
        )
        return subscription.stream_updates(KlineEvent.model_validate)
