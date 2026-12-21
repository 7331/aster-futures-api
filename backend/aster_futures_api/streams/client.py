import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from datetime import UTC, datetime
from ssl import SSLCertVerificationError
from urllib.parse import quote

from pydantic import JsonValue, ValidationError
import structlog
from websockets.asyncio.client import ClientConnection, connect
from websockets.client import process_exception
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK, WebSocketException

from aster_futures_api.streams.enums import StreamEventKind
from aster_futures_api.streams.models import (
    BookTickerUpdate,
    KlineEvent,
    MarkPriceUpdate,
    StreamEvent,
    StreamMessage,
    StreamSettings,
)

logger = structlog.get_logger(__name__)


class StreamClient:
    def __init__(self, *, configuration: StreamSettings, on_event: Callable[[StreamEvent], None] | None) -> None:
        self.configuration = configuration
        self.on_event = on_event
        self.connections: set[ClientConnection] = set()
        self.openings: set[asyncio.Task[ClientConnection]] = set()
        self.closed = asyncio.Event()

    async def aclose(self) -> None:
        self.closed.set()
        for opening in tuple(self.openings):
            opening.cancel()
        if self.openings:
            await asyncio.wait(tuple(self.openings))
        async with asyncio.TaskGroup() as group:
            for connection in tuple(self.connections):
                group.create_task(connection.close())

    async def open_connection(self, url: str) -> ClientConnection:
        connection = await connect(
            url,
            ping_interval=self.configuration.ping_interval_seconds,
            open_timeout=self.configuration.open_timeout_seconds,
        )
        self.connections.add(connection)
        return connection

    async def connect_channel(self, url: str) -> ClientConnection:
        opening = asyncio.create_task(self.open_connection(url))
        self.openings.add(opening)
        try:
            return await opening
        finally:
            self.openings.discard(opening)


class Subscription:
    def __init__(
        self, *, client: StreamClient, channels: tuple[str, ...], label: str, idle_seconds: int | None
    ) -> None:
        self.client = client
        self.configuration = client.configuration
        self.channels = channels
        self.url = str(self.configuration.stream_url) + quote("/".join(channels), safe="/!@")
        self.label = label
        self.idle_seconds = idle_seconds
        self.delay_seconds = self.configuration.reconnect_seconds
        self.reconnecting = False
        self.reason = "closed"
        self.next_warning = 0.0
        self.last_event_times: dict[str, int] = {}

    def report_event(self, *, kind: StreamEventKind, reason: str | None = None, dropped: int = 0) -> None:
        if self.client.on_event is not None:
            self.client.on_event(
                StreamEvent(stream=self.label, channels=self.channels, kind=kind, reason=reason, dropped=dropped)
            )

    def report_bad_message(self, *, reason: str, dropped: int = 1) -> None:
        self.report_event(kind=StreamEventKind.BAD_MESSAGE, reason=reason, dropped=dropped)
        now = asyncio.get_running_loop().time()
        if now >= self.next_warning:
            logger.warning(
                "stream_bad_message", stream=self.label, channel=self.channels[0], reason=reason, dropped=dropped
            )
            self.next_warning = now + self.configuration.warning_interval_seconds

    def rejection_reason(
        self, update: MarkPriceUpdate | BookTickerUpdate | KlineEvent, *, now_milliseconds: int
    ) -> str | None:
        age = abs(now_milliseconds - update.event_time_milliseconds)
        if self.idle_seconds is not None and age > self.idle_seconds * 1_000:
            return "stale"
        if update.event_time_milliseconds < self.last_event_times.get(update.symbol, 0):
            return "out_of_order"
        return None

    def select_recent[Update: MarkPriceUpdate | BookTickerUpdate | KlineEvent](self, update: Update) -> Update | None:
        now_milliseconds = round(datetime.now(UTC).timestamp() * 1_000)
        if reason := self.rejection_reason(update, now_milliseconds=now_milliseconds):
            self.report_bad_message(reason=reason)
            return None
        self.last_event_times[update.symbol] = update.event_time_milliseconds
        return update

    def select_marks(self, updates: tuple[JsonValue, ...]) -> tuple[MarkPriceUpdate, ...] | None:
        if not updates:
            self.report_bad_message(reason="empty")
            return None
        now_milliseconds = round(datetime.now(UTC).timestamp() * 1_000)
        recent: dict[str, MarkPriceUpdate] = {}
        dropped = dict.fromkeys(("invalid", "stale", "duplicate", "out_of_order"), 0)
        for row in updates:
            try:
                update = MarkPriceUpdate.model_validate(row)
            except ValidationError:
                dropped["invalid"] += 1
                continue
            if reason := self.rejection_reason(update, now_milliseconds=now_milliseconds):
                dropped[reason] += 1
                continue
            if previous := recent.get(update.symbol):
                dropped["duplicate"] += 1
                if previous.event_time_milliseconds >= update.event_time_milliseconds:
                    continue
            recent[update.symbol] = update
        for update in recent.values():
            self.last_event_times[update.symbol] = update.event_time_milliseconds
        for reason, count in dropped.items():
            if count:
                self.report_bad_message(reason=reason, dropped=count)
        return tuple(recent.values()) if recent else None

    async def stream_updates[Data, Value](
        self, *, message_type: type[StreamMessage[Data]], select: Callable[[Data], Value | None]
    ) -> AsyncGenerator[Value]:
        while not self.client.closed.is_set():
            try:
                connection = await self.client.connect_channel(self.url)
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if self.client.closed.is_set() and task is not None and not task.cancelling():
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
                    self.client.connections.discard(connection)
                    await connection.close()
            if not self.client.closed.is_set():
                await self.wait_to_reconnect()

    async def wait_to_reconnect(self) -> None:
        self.reconnecting = True
        self.report_event(kind=StreamEventKind.RECONNECTING, reason=self.reason)
        logger.warning(
            "stream_reconnecting",
            stream=self.label,
            channel=self.channels[0],
            stream_count=len(self.channels),
            reconnect_in_seconds=self.delay_seconds,
            reason=self.reason,
        )
        try:
            async with asyncio.timeout(self.delay_seconds):
                await self.client.closed.wait()
        except TimeoutError:
            self.delay_seconds = min(self.delay_seconds * 2, self.configuration.maximum_reconnect_seconds)

    def report_connected(self) -> None:
        kind = StreamEventKind.RECOVERED if self.reconnecting else StreamEventKind.CONNECTED
        self.report_event(kind=kind)
        logger.info(
            "stream_recovered" if self.reconnecting else "stream_connected",
            stream=self.label,
            channel=self.channels[0],
            stream_count=len(self.channels),
        )
        self.delay_seconds = self.configuration.reconnect_seconds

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
        while not self.client.closed.is_set():
            try:
                raw = await self.receive_message(connection, deadline=deadline)
            except TimeoutError:
                self.reason = "idle_timeout"
                self.report_event(kind=StreamEventKind.STALLED, reason=self.reason)
                logger.warning(
                    "stream_stalled", stream=self.label, channel=self.channels[0], idle_seconds=self.idle_seconds
                )
                return
            except ConnectionClosedOK:
                self.reason = "normal_close"
                return
            except (ConnectionClosed, OSError) as error:
                self.reason = type(error).__name__
                return
            if self.client.closed.is_set():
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
        match message.data:
            case MarkPriceUpdate(symbol=symbol) if message.stream != f"{symbol.lower()}@markPrice@1s":
                self.report_bad_message(reason="unexpected_symbol")
                return None
            case KlineEvent(symbol=symbol, kline=kline) if (
                symbol != kline.symbol or message.stream != f"{symbol.lower()}@kline_{kline.interval}"
            ):
                self.report_bad_message(reason="unexpected_symbol")
                return None
        return select(message.data)
