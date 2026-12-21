import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from ssl import SSLCertVerificationError
import time
from urllib.parse import quote, urlsplit

from pydantic import ValidationError
import structlog
from websockets.asyncio.client import ClientConnection, connect
from websockets.client import process_exception
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK, WebSocketException

from aster_futures_api.models import normalize_symbol
from aster_futures_api.streams.enums import StreamEventKind
from aster_futures_api.streams.models import (
    BookTickerUpdate,
    KlineEvent,
    KlineMessage,
    LiquidationEvent,
    MarkBatch,
    MarkMessage,
    MarkPriceUpdate,
    StreamEvent,
    StreamMessage,
    StreamUpdate,
)

log = structlog.get_logger(__name__)
STREAM_PING_SECONDS = 15
STREAM_OPEN_TIMEOUT_SECONDS = 30
STREAM_RECONNECT_SECONDS = 3
STREAM_MAXIMUM_RECONNECT_SECONDS = 30
MARK_TIMEOUT_SECONDS = 5
BOOK_TIMEOUT_SECONDS = 15
KLINE_TIMEOUT_SECONDS = 120
BAD_MESSAGE_REPORT_SECONDS = 600


class AsterStreamsAPI:
    def __init__(self, *, stream_url: str, on_event: Callable[[StreamEvent], None] | None = None) -> None:
        try:
            address = urlsplit(stream_url)
            port = address.port
        except ValueError:
            raise ValueError("Expected a valid Aster stream URL") from None
        if (
            address.scheme not in {"ws", "wss"}
            or not address.hostname
            or port == 0
            or address.username is not None
            or address.fragment
            or address.query != "streams="
        ):
            raise ValueError("Expected a WebSocket URL ending in ?streams= without credentials")
        self.stream_url = stream_url
        self.on_event = on_event
        self.connections: set[ClientConnection] = set()
        self.openings: set[asyncio.Task[ClientConnection]] = set()
        self.closed = asyncio.Event()

    async def close(self) -> None:
        self.closed.set()
        for opening in tuple(self.openings):
            opening.cancel()
        if self.openings:
            await asyncio.wait(tuple(self.openings))
        async with asyncio.TaskGroup() as group:
            for connection in tuple(self.connections):
                group.create_task(connection.close())

    def stream_mark_price(self, *, symbol: str) -> AsyncGenerator[MarkPriceUpdate]:
        channel = f"{normalize_symbol(symbol).lower()}@markPrice@1s"
        subscription = _Subscription(streams=self, channels=(channel,), label="mark", idle_seconds=MARK_TIMEOUT_SECONDS)
        return subscription.stream_updates(message_type=MarkMessage, select=subscription.select_recent)

    def stream_mark_price_batches(self) -> AsyncGenerator[tuple[MarkPriceUpdate, ...]]:
        subscription = _Subscription(
            streams=self, channels=("!markPrice@arr@1s",), label="mark", idle_seconds=MARK_TIMEOUT_SECONDS
        )
        return subscription.stream_updates(message_type=StreamMessage[MarkBatch], select=subscription.select_marks)

    async def stream_mark_prices(self) -> AsyncGenerator[MarkPriceUpdate]:
        async with aclosing(self.stream_mark_price_batches()) as batches:
            async for updates in batches:
                for update in updates:
                    if self.closed.is_set():
                        return
                    yield update

    def stream_book_tickers(self) -> AsyncGenerator[BookTickerUpdate]:
        subscription = _Subscription(
            streams=self, channels=("!bookTicker",), label="book_ticker", idle_seconds=BOOK_TIMEOUT_SECONDS
        )
        return subscription.stream_updates(
            message_type=StreamMessage[BookTickerUpdate], select=subscription.select_recent
        )

    def stream_liquidations(self) -> AsyncGenerator[LiquidationEvent]:
        subscription = _Subscription(
            streams=self, channels=("!forceOrder@arr",), label="liquidation", idle_seconds=None
        )
        return subscription.stream_updates(message_type=StreamMessage[LiquidationEvent], select=lambda event: event)

    def stream_minute_klines(self, *, symbols: Sequence[str]) -> AsyncGenerator[KlineEvent]:
        if not symbols or isinstance(symbols, str):
            raise ValueError("Expected a sequence of futures symbols")
        channels = tuple(dict.fromkeys(f"{normalize_symbol(symbol).lower()}@kline_1m" for symbol in symbols))
        subscription = _Subscription(streams=self, channels=channels, label="kline", idle_seconds=KLINE_TIMEOUT_SECONDS)
        return subscription.stream_updates(message_type=KlineMessage, select=subscription.select_kline)


class _Subscription:
    def __init__(
        self, *, streams: AsterStreamsAPI, channels: tuple[str, ...], label: str, idle_seconds: int | None
    ) -> None:
        self.streams = streams
        self.channels = channels
        self.url = streams.stream_url + quote("/".join(channels), safe="/!@")
        self.label = label
        self.idle_seconds = idle_seconds
        self.delay_seconds = STREAM_RECONNECT_SECONDS
        self.reconnecting = False
        self.reason = "closed"
        self.next_warning = 0.0
        self.last_kline_times: dict[str, int] = {}

    async def open_connection(self, url: str) -> ClientConnection:
        connection = await connect(url, ping_interval=STREAM_PING_SECONDS, open_timeout=STREAM_OPEN_TIMEOUT_SECONDS)
        self.streams.connections.add(connection)
        return connection

    async def connect_channel(self, url: str) -> ClientConnection:
        opening = asyncio.create_task(self.open_connection(url))
        self.streams.openings.add(opening)
        try:
            return await opening
        finally:
            self.streams.openings.discard(opening)

    def report_event(self, *, kind: StreamEventKind, reason: str | None = None, dropped: int = 0) -> None:
        if self.streams.on_event is not None:
            self.streams.on_event(
                StreamEvent(stream=self.label, channels=self.channels, kind=kind, reason=reason, dropped=dropped)
            )

    def report_bad_message(self, *, reason: str, dropped: int = 1) -> None:
        self.report_event(kind=StreamEventKind.BAD_MESSAGE, reason=reason, dropped=dropped)
        now = time.monotonic()
        if now >= self.next_warning:
            log.warning(
                "aster_stream_bad_message", stream=self.label, channel=self.channels[0], reason=reason, dropped=dropped
            )
            self.next_warning = now + BAD_MESSAGE_REPORT_SECONDS

    def select_recent[Update: StreamUpdate](self, update: Update) -> Update | None:
        age = abs(time.time_ns() // 1_000_000 - update.event_time_milliseconds)
        if self.idle_seconds is not None and age > self.idle_seconds * 1_000:
            self.report_bad_message(reason="stale")
            return None
        return update

    def select_kline(self, event: KlineEvent) -> KlineEvent | None:
        if self.select_recent(event) is None:
            return None
        if event.event_time_milliseconds < self.last_kline_times.get(event.symbol, 0):
            self.report_bad_message(reason="out_of_order")
            return None
        self.last_kline_times[event.symbol] = event.event_time_milliseconds
        return event

    def select_marks(self, updates: MarkBatch) -> tuple[MarkPriceUpdate, ...] | None:
        if not updates:
            self.report_bad_message(reason="empty")
            return None
        now = time.time_ns() // 1_000_000
        recent: dict[str, MarkPriceUpdate] = {}
        invalid = stale = duplicates = 0
        for update in updates:
            if update is None:
                invalid += 1
                continue
            if abs(now - update.event_time_milliseconds) > MARK_TIMEOUT_SECONDS * 1_000:
                stale += 1
                continue
            if previous := recent.get(update.symbol):
                duplicates += 1
                if previous.event_time_milliseconds >= update.event_time_milliseconds:
                    continue
            recent[update.symbol] = update
        for reason, dropped in (("invalid", invalid), ("stale", stale), ("duplicate", duplicates)):
            if dropped:
                self.report_bad_message(reason=reason, dropped=dropped)
        return tuple(recent.values()) if recent else None

    async def stream_updates[Data, Value](
        self, *, message_type: type[StreamMessage[Data]], select: Callable[[Data], Value | None]
    ) -> AsyncGenerator[Value]:
        while not self.streams.closed.is_set():
            try:
                connection = await self.connect_channel(self.url)
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if self.streams.closed.is_set() and task is not None and not task.cancelling():
                    return
                raise
            except SSLCertVerificationError, PermissionError:
                raise
            except (WebSocketException, OSError) as error:
                if process_exception(error) is not None:
                    raise
                self.reason = type(error).__name__
            else:
                try:
                    async with aclosing(
                        self.read_updates(connection, message_type=message_type, select=select)
                    ) as updates:
                        async for update in updates:
                            yield update
                finally:
                    self.streams.connections.discard(connection)
                    await connection.close()
            if not self.streams.closed.is_set():
                await self.wait_to_reconnect()

    async def wait_to_reconnect(self) -> None:
        self.reconnecting = True
        self.report_event(kind=StreamEventKind.RECONNECTING, reason=self.reason)
        log.warning(
            "aster_stream_reconnecting",
            stream=self.label,
            channel=self.channels[0],
            stream_count=len(self.channels),
            reconnect_in_seconds=self.delay_seconds,
            reason=self.reason,
        )
        try:
            async with asyncio.timeout(self.delay_seconds):
                await self.streams.closed.wait()
        except TimeoutError:
            self.delay_seconds = min(self.delay_seconds * 2, STREAM_MAXIMUM_RECONNECT_SECONDS)

    def report_connected(self) -> None:
        kind = StreamEventKind.RECOVERED if self.reconnecting else StreamEventKind.CONNECTED
        self.report_event(kind=kind)
        log.info(
            "aster_stream_recovered" if self.reconnecting else "aster_stream_connected",
            stream=self.label,
            channel=self.channels[0],
            stream_count=len(self.channels),
        )
        self.delay_seconds = STREAM_RECONNECT_SECONDS

    @staticmethod
    async def receive_message(connection: ClientConnection, *, deadline: float | None) -> bytes:
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        async with asyncio.timeout_at(deadline):
            return await connection.recv(decode=False)

    async def read_updates[Data, Value](
        self,
        connection: ClientConnection,
        *,
        message_type: type[StreamMessage[Data]],
        select: Callable[[Data], Value | None],
    ) -> AsyncGenerator[Value]:
        first_message = True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.idle_seconds if self.idle_seconds is not None else None
        while not self.streams.closed.is_set():
            try:
                raw = await self.receive_message(connection, deadline=deadline)
            except TimeoutError:
                self.reason = "idle_timeout"
                self.report_event(kind=StreamEventKind.STALLED, reason=self.reason)
                log.warning(
                    "aster_stream_stalled", stream=self.label, channel=self.channels[0], idle_seconds=self.idle_seconds
                )
                return
            except ConnectionClosedOK:
                self.reason = "normal_close"
                return
            except (ConnectionClosed, OSError) as error:
                self.reason = type(error).__name__
                return
            if self.streams.closed.is_set():
                return
            if (payload := self.parse_message(raw, message_type=message_type, select=select)) is None:
                continue
            if first_message:
                self.report_connected()
                first_message = False
            yield payload
            if self.idle_seconds is not None:
                deadline = loop.time() + self.idle_seconds

    def parse_message[Data, Value](
        self, raw: bytes, *, message_type: type[StreamMessage[Data]], select: Callable[[Data], Value | None]
    ) -> Value | None:
        try:
            message = message_type.model_validate_json(raw)
        except ValidationError:
            self.report_bad_message(reason="invalid")
            return None
        if message.stream not in self.channels:
            self.report_bad_message(reason="unexpected_stream")
            return None
        return select(message.data)
