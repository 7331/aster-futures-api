import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from functools import partial
from ssl import SSLCertVerificationError
import time
from urllib.parse import quote, urlsplit

from pydantic import ValidationError
import structlog
from websockets.asyncio.client import ClientConnection, connect
from websockets.client import process_exception
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK, WebSocketException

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
from aster_futures_api.infrastructure.aster_api.schemas import AsterInputError, normalize_symbol
from aster_futures_api.infrastructure.aster_streams.schemas import (
    BookTickerUpdate,
    KlineEvent,
    KlineMessage,
    LiquidationEvent,
    MarkBatch,
    MarkMessage,
    MarkPriceUpdate,
    StreamEvent,
    StreamEventKind,
    StreamMessage,
    StreamUpdate,
)

log = structlog.get_logger(__name__)


class AsterStreams:
    def __init__(
        self, *, stream_url: str = ASTER_STREAM_URL, on_event: Callable[[StreamEvent], None] | None = None
    ) -> None:
        try:
            address = urlsplit(stream_url)
            port = address.port
        except ValueError:
            raise AsterInputError("Expected a valid Aster stream URL") from None
        if (
            address.scheme not in {"ws", "wss"}
            or not address.hostname
            or port == 0
            or address.username is not None
            or address.fragment
            or address.query != "streams="
        ):
            raise AsterInputError("Expected a WebSocket URL ending in ?streams= without credentials")
        self.stream_url = stream_url
        self.on_event = on_event
        self.connections: set[ClientConnection] = set()
        self.openings: set[asyncio.Task[ClientConnection]] = set()
        self.closed = asyncio.Event()
        self.next_warning: dict[str, float] = {}
        self.last_kline_times: dict[str, int] = {}

    async def close(self) -> None:
        self.closed.set()
        for opening in tuple(self.openings):
            opening.cancel()
        if self.openings:
            await asyncio.wait(tuple(self.openings))
        async with asyncio.TaskGroup() as group:
            for connection in tuple(self.connections):
                group.create_task(connection.close())

    def stream_mark_price(self, symbol: str) -> AsyncGenerator[MarkPriceUpdate]:
        symbol = normalize_symbol(symbol)
        return self.stream_messages(
            (f"{symbol.lower()}@markPrice@1s",),
            label="mark",
            message_type=MarkMessage,
            idle_seconds=MARK_TIMEOUT_SECONDS,
            select=partial(self.select_recent, label="mark", age_seconds=MARK_TIMEOUT_SECONDS),
        )

    def stream_mark_price_batches(self) -> AsyncGenerator[tuple[MarkPriceUpdate, ...]]:
        return self.stream_messages(
            ("!markPrice@arr@1s",),
            label="mark",
            message_type=StreamMessage[MarkBatch],
            idle_seconds=MARK_TIMEOUT_SECONDS,
            select=self.select_marks,
        )

    async def stream_mark_prices(self) -> AsyncGenerator[MarkPriceUpdate]:
        async with aclosing(self.stream_mark_price_batches()) as batches:
            async for updates in batches:
                for update in updates:
                    if self.closed.is_set():
                        return
                    yield update

    def stream_book_tickers(self) -> AsyncGenerator[BookTickerUpdate]:
        return self.stream_messages(
            ("!bookTicker",),
            label="book_ticker",
            message_type=StreamMessage[BookTickerUpdate],
            idle_seconds=BOOK_TIMEOUT_SECONDS,
            select=partial(self.select_recent, label="book_ticker", age_seconds=BOOK_TIMEOUT_SECONDS),
        )

    def stream_liquidations(self) -> AsyncGenerator[LiquidationEvent]:
        return self.stream_messages(
            ("!forceOrder@arr",),
            label="liquidation",
            message_type=StreamMessage[LiquidationEvent],
            idle_seconds=None,
            select=lambda event: event,
        )

    def stream_minute_klines(self, symbols: Sequence[str]) -> AsyncGenerator[KlineEvent]:
        if not symbols or isinstance(symbols, str):
            raise AsterInputError("Expected a sequence of futures symbols")
        channels = tuple(dict.fromkeys(f"{normalize_symbol(symbol).lower()}@kline_1m" for symbol in symbols))
        return self.stream_messages(
            channels,
            label="kline",
            message_type=KlineMessage,
            idle_seconds=KLINE_TIMEOUT_SECONDS,
            select=self.select_kline,
        )

    def report_event(self, label: str, *, kind: StreamEventKind, reason: str | None = None, dropped: int = 0) -> None:
        if self.on_event is not None:
            self.on_event(StreamEvent(stream=label, kind=kind, reason=reason, dropped=dropped))

    def report_bad_message(self, label: str, *, reason: str, dropped: int = 1) -> None:
        self.report_event(label, kind=StreamEventKind.BAD_MESSAGE, reason=reason, dropped=dropped)
        now = time.monotonic()
        if now >= self.next_warning.get(label, 0.0):
            log.warning("aster_stream_bad_message", stream=label, reason=reason, dropped=dropped)
            self.next_warning[label] = now + BAD_MESSAGE_REPORT_SECONDS

    def select_recent[Update: StreamUpdate](self, update: Update, *, label: str, age_seconds: int) -> Update | None:
        if abs(time.time_ns() // 1_000_000 - update.event_time_milliseconds) > age_seconds * 1_000:
            self.report_bad_message(label, reason="stale")
            return None
        return update

    def select_kline(self, event: KlineEvent) -> KlineEvent | None:
        if self.select_recent(event, label="kline", age_seconds=KLINE_TIMEOUT_SECONDS) is None:
            return None
        self.last_kline_times[event.symbol] = event.event_time_milliseconds
        return event

    def select_marks(self, updates: MarkBatch) -> tuple[MarkPriceUpdate, ...] | None:
        if not updates:
            self.report_bad_message("mark", reason="empty")
            return None
        now = time.time_ns() // 1_000_000
        valid = tuple(update for update in updates if update is not None)
        recent = tuple(
            update for update in valid if abs(now - update.event_time_milliseconds) <= MARK_TIMEOUT_SECONDS * 1_000
        )
        if len(valid) < len(updates):
            self.report_bad_message("mark", reason="invalid", dropped=len(updates) - len(valid))
        if len(recent) < len(valid):
            self.report_bad_message("mark", reason="stale", dropped=len(valid) - len(recent))
        return recent or None

    async def open_connection(self, url: str) -> ClientConnection:
        connection = await connect(url, ping_interval=STREAM_PING_SECONDS, open_timeout=STREAM_OPEN_TIMEOUT_SECONDS)
        self.connections.add(connection)
        return connection

    async def connect_channel(self, url: str) -> ClientConnection:
        opening = asyncio.create_task(self.open_connection(url))
        self.openings.add(opening)
        try:
            return await opening
        finally:
            self.openings.discard(opening)

    def stream_messages[Data, Value](
        self,
        channels: tuple[str, ...],
        *,
        label: str,
        message_type: type[StreamMessage[Data]],
        idle_seconds: int | None,
        select: Callable[[Data], Value | None],
    ) -> AsyncGenerator[Value]:
        subscription = Subscription(
            streams=self,
            channels=channels,
            label=label,
            message_type=message_type,
            idle_seconds=idle_seconds,
            select=select,
        )
        return subscription.stream_updates()


class Subscription[Data, Value]:
    def __init__(
        self,
        *,
        streams: AsterStreams,
        channels: tuple[str, ...],
        label: str,
        message_type: type[StreamMessage[Data]],
        idle_seconds: int | None,
        select: Callable[[Data], Value | None],
    ) -> None:
        self.streams = streams
        self.channels = frozenset(channels)
        self.url = streams.stream_url + quote("/".join(channels), safe="/!@")
        self.label = label
        self.message_type = message_type
        self.idle_seconds = idle_seconds
        self.select = select
        self.delay_seconds = STREAM_RECONNECT_SECONDS
        self.reconnecting = False
        self.reason = "closed"

    async def stream_updates(self) -> AsyncGenerator[Value]:
        while not self.streams.closed.is_set():
            try:
                connection = await self.streams.connect_channel(self.url)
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
                    async with aclosing(self.read_updates(connection)) as updates:
                        async for update in updates:
                            yield update
                finally:
                    self.streams.connections.discard(connection)
                    await connection.close()
            if not self.streams.closed.is_set():
                await self.wait_to_reconnect()

    async def wait_to_reconnect(self) -> None:
        self.reconnecting = True
        self.streams.report_event(self.label, kind=StreamEventKind.RECONNECTING, reason=self.reason)
        log.warning(
            "aster_stream_reconnecting",
            stream=self.label,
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
        self.streams.report_event(self.label, kind=kind)
        log.info(
            "aster_stream_recovered" if self.reconnecting else "aster_stream_connected",
            stream=self.label,
            stream_count=len(self.channels),
        )
        self.delay_seconds = STREAM_RECONNECT_SECONDS

    @staticmethod
    async def receive_message(connection: ClientConnection, *, deadline: float | None) -> bytes:
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        async with asyncio.timeout_at(deadline):
            return await connection.recv(decode=False)

    async def read_updates(self, connection: ClientConnection) -> AsyncGenerator[Value]:
        first_message = True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.idle_seconds if self.idle_seconds is not None else None
        while not self.streams.closed.is_set():
            try:
                raw = await self.receive_message(connection, deadline=deadline)
            except TimeoutError:
                self.reason = "idle_timeout"
                self.streams.report_event(self.label, kind=StreamEventKind.STALLED, reason=self.reason)
                log.warning("aster_stream_stalled", stream=self.label, idle_seconds=self.idle_seconds)
                return
            except ConnectionClosedOK:
                self.reason = "normal_close"
                return
            except (ConnectionClosed, OSError) as error:
                self.reason = type(error).__name__
                return
            if self.streams.closed.is_set():
                return
            if (payload := self.parse_message(raw)) is None:
                continue
            if first_message:
                self.report_connected()
                first_message = False
            yield payload
            if self.idle_seconds is not None:
                deadline = loop.time() + self.idle_seconds

    def parse_message(self, raw: bytes) -> Value | None:
        try:
            message = self.message_type.model_validate_json(raw)
        except ValidationError:
            self.streams.report_bad_message(self.label, reason="invalid")
            return None
        if message.stream not in self.channels:
            self.streams.report_bad_message(self.label, reason="unexpected_stream")
            return None
        return self.select(message.data)
