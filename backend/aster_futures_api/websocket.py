import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from enum import StrEnum
import time

from pydantic import ValidationError, field_validator
import structlog
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosedOK, WebSocketException

from aster_futures_api.configuration import (
    ASTER_STREAM_URL,
    BAD_MESSAGE_REPORT_SECONDS,
    BOOK_TIMEOUT_SECONDS,
    KLINE_TIMEOUT_SECONDS,
    MARK_TIMEOUT_SECONDS,
    STREAM_MAXIMUM_RECONNECT_SECONDS,
    STREAM_OPEN_TIMEOUT_SECONDS,
    STREAM_PING_SECONDS,
    STREAM_RECONNECT_SECONDS,
)
from aster_futures_api.schemas import AsterModel, BookTickerUpdate, KlineEvent, LiquidationEvent, MarkPriceUpdate

log = structlog.get_logger()


class StreamEventKind(StrEnum):
    CONNECTED = "connected"
    RECOVERED = "recovered"
    BAD_MESSAGE = "bad_messages"
    STALLED = "stalls"
    RECONNECTING = "reconnects"


@dataclass(frozen=True, slots=True, kw_only=True)
class StreamEvent:
    stream: str
    kind: StreamEventKind
    reason: str | None = None


class StreamMessage[Payload](AsterModel):
    stream: str
    data: Payload

    def payload_for(self, subscriptions: frozenset[str]) -> Payload:
        if self.stream not in subscriptions:
            raise ValueError("Unsubscribed stream")
        return self.data


class MarkPriceMessage(StreamMessage[list[MarkPriceUpdate]]):
    @field_validator("data")
    @classmethod
    def validate_fresh_marks(cls, updates: list[MarkPriceUpdate]) -> list[MarkPriceUpdate]:
        now_milliseconds = time.time_ns() // 1_000_000
        fresh = [
            update
            for update in updates
            if abs(now_milliseconds - update.event_time_milliseconds) <= MARK_TIMEOUT_SECONDS * 1000
        ]
        if not fresh:
            raise ValueError("Expected recent mark prices")
        return fresh


class StreamStalledError(TimeoutError):
    pass


class AsterStreams:
    def __init__(
        self, *, stream_url: str = ASTER_STREAM_URL, on_event: Callable[[StreamEvent], None] | None = None
    ) -> None:
        self._stream_url = stream_url
        self._on_event = on_event
        self._connections: set[ClientConnection] = set()
        self._closed = asyncio.Event()

    async def close(self) -> None:
        self._closed.set()
        await asyncio.gather(*(connection.close() for connection in self._connections))

    def stream_mark_price_batches(self) -> AsyncGenerator[list[MarkPriceUpdate]]:
        return self._stream(
            ("!markPrice@arr@1s",),
            label="mark",
            message_type=MarkPriceMessage,
            idle_seconds=MARK_TIMEOUT_SECONDS,
        )

    async def stream_mark_prices(self) -> AsyncGenerator[MarkPriceUpdate]:
        async with aclosing(self.stream_mark_price_batches()) as messages:
            async for updates in messages:
                for update in updates:
                    yield update

    def stream_book_tickers(self) -> AsyncGenerator[BookTickerUpdate]:
        return self._stream(
            ("!bookTicker",),
            label="book_ticker",
            message_type=StreamMessage[BookTickerUpdate],
            idle_seconds=BOOK_TIMEOUT_SECONDS,
        )

    def stream_liquidations(self) -> AsyncGenerator[LiquidationEvent]:
        return self._stream(
            ("!forceOrder@arr",),
            label="liquidation",
            message_type=StreamMessage[LiquidationEvent],
            idle_seconds=None,
        )

    def stream_minute_klines(self, symbols: Sequence[str]) -> AsyncGenerator[KlineEvent]:
        if (
            not symbols
            or isinstance(symbols, str)
            or any(not symbol.replace("-", "").replace("_", "").isalnum() for symbol in symbols)
        ):
            raise ValueError("Expected a sequence of futures symbols")
        return self._stream(
            tuple(f"{symbol.lower()}@kline_1m" for symbol in symbols),
            label="kline",
            message_type=StreamMessage[KlineEvent],
            idle_seconds=KLINE_TIMEOUT_SECONDS,
        )

    def _report(self, label: str, *, kind: StreamEventKind, reason: str | None = None) -> None:
        if self._on_event is not None:
            self._on_event(StreamEvent(stream=label, kind=kind, reason=reason))

    async def _stream[Payload](
        self,
        channels: tuple[str, ...],
        *,
        label: str,
        message_type: type[StreamMessage[Payload]],
        idle_seconds: int | None,
    ) -> AsyncGenerator[Payload]:
        url = self._stream_url + "/".join(channels)
        subscriptions = frozenset(channels)
        delay_seconds = STREAM_RECONNECT_SECONDS
        reconnecting = False
        while not self._closed.is_set():
            try:
                async with connect(
                    url,
                    ping_interval=STREAM_PING_SECONDS,
                    open_timeout=STREAM_OPEN_TIMEOUT_SECONDS,
                ) as connection:
                    messages = self._receive(
                        connection,
                        subscriptions=subscriptions,
                        label=label,
                        message_type=message_type,
                        idle_seconds=idle_seconds,
                    )
                    async with aclosing(messages):
                        first_message = True
                        async for payload in messages:
                            if first_message:
                                kind = StreamEventKind.RECOVERED if reconnecting else StreamEventKind.CONNECTED
                                self._report(label, kind=kind)
                                log.info(
                                    "stream_recovered" if reconnecting else "stream_connected",
                                    stream=label,
                                    stream_count=len(channels),
                                )
                                delay_seconds = STREAM_RECONNECT_SECONDS
                                first_message = False
                            yield payload
            except (WebSocketException, OSError, TimeoutError) as error:
                if self._closed.is_set():
                    return
                reason = "normal_close" if isinstance(error, ConnectionClosedOK) else type(error).__name__
                if isinstance(error, StreamStalledError):
                    self._report(label, kind=StreamEventKind.STALLED, reason=reason)
                    log.warning("stream_stalled", stream=label, idle_seconds=idle_seconds)
                self._report(label, kind=StreamEventKind.RECONNECTING, reason=reason)
                log.warning(
                    "stream_reconnecting",
                    stream=label,
                    stream_count=len(channels),
                    reconnect_in_seconds=delay_seconds,
                    error=reason,
                )
                reconnecting = True
                try:
                    await asyncio.wait_for(self._closed.wait(), timeout=delay_seconds)
                except TimeoutError:
                    delay_seconds = min(delay_seconds * 2, STREAM_MAXIMUM_RECONNECT_SECONDS)

    async def _receive[Payload](
        self,
        connection: ClientConnection,
        *,
        subscriptions: frozenset[str],
        label: str,
        message_type: type[StreamMessage[Payload]],
        idle_seconds: int | None,
    ) -> AsyncGenerator[Payload]:
        self._connections.add(connection)
        loop = asyncio.get_running_loop()
        last_valid = loop.time()
        next_warning = 0.0
        try:
            while not self._closed.is_set():
                deadline = last_valid + idle_seconds if idle_seconds is not None else None
                raw = await _receive_before(connection, deadline=deadline)
                try:
                    payload = message_type.model_validate_json(raw).payload_for(subscriptions)
                except ValueError as error:
                    reason = (
                        error.errors(include_input=False)[0]["type"]
                        if isinstance(error, ValidationError)
                        else "unexpected_stream"
                    )
                    self._report(label, kind=StreamEventKind.BAD_MESSAGE, reason=reason)
                    if loop.time() >= next_warning:
                        log.warning("stream_message_unreadable", stream=label, reason=reason)
                        next_warning = loop.time() + BAD_MESSAGE_REPORT_SECONDS
                    continue
                last_valid = loop.time()
                yield payload
        finally:
            self._connections.discard(connection)


async def _receive_before(connection: ClientConnection, *, deadline: float | None) -> bytes:
    if deadline is None:
        return await connection.recv(decode=False)
    if asyncio.get_running_loop().time() >= deadline:
        raise StreamStalledError
    try:
        async with asyncio.timeout_at(deadline):
            return await connection.recv(decode=False)
    except TimeoutError as error:
        raise StreamStalledError from error
