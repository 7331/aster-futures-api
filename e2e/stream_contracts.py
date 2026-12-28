import asyncio
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from datetime import UTC, datetime
from decimal import Decimal
from http import HTTPStatus
import unittest

from aster_futures_api.streams.enums import StreamEventKind
from aster_futures_api.streams.models import StreamEvent, StreamSettings
from aster_futures_api.streams.service import StreamsAPI
from pydantic import JsonValue, TypeAdapter
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import InvalidStatus
from websockets.http11 import Request, Response

FRAME = TypeAdapter(JsonValue)
MARK_CHANNEL = "!markPrice@arr@1s"


def current_milliseconds() -> int:
    return round(datetime.now(UTC).timestamp() * 1_000)


def mark(symbol: str, *, timestamp: int | None = None) -> dict[str, JsonValue]:
    return {
        "s": symbol,
        "E": current_milliseconds() if timestamp is None else timestamp,
        "p": "12.34",
        "i": "12.31",
        "r": "",
    }


async def send_marks(connection: ServerConnection) -> None:
    await connection.send(
        FRAME.dump_json(
            {
                "stream": MARK_CHANNEL,
                "data": [mark("BTCUSDT"), mark("OLDUSDT", timestamp=1), {"s": "BROKEN"}, mark("ETHUSDT")],
            }
        )
    )
    await connection.wait_closed()


class StreamContracts(unittest.IsolatedAsyncioTestCase):
    async def open_streams(
        self,
        handler: Callable[[ServerConnection], Awaitable[None]],
        *,
        on_event: Callable[[StreamEvent], None] | None = None,
        process_request: Callable[[ServerConnection, Request], Awaitable[Response | None]] | None = None,
        reconnect_seconds: int = 0,
    ) -> StreamsAPI:
        server = await self.enterAsyncContext(serve(handler, "127.0.0.1", 0, process_request=process_request))
        port = server.sockets[0].getsockname()[1]
        streams = StreamsAPI(
            configuration=StreamSettings(
                stream_url=f"ws://127.0.0.1:{port}/stream?streams=",
                mark_timeout_seconds=1,
                reconnect_seconds=reconnect_seconds,
            ),
            on_event=on_event,
        )
        self.addAsyncCleanup(streams.aclose)
        return streams

    async def test_callback_io_failure_propagates_without_reconnect(self) -> None:
        events: list[StreamEventKind] = []

        def reject_event(event: StreamEvent) -> None:
            events.append(event.kind)
            if event.kind is StreamEventKind.CONNECTED:
                raise OSError("consumer failed")

        streams = await self.open_streams(send_marks, on_event=reject_event)
        async with asyncio.timeout(2), aclosing(streams.stream_mark_price_batches()) as batches:
            with self.assertRaisesRegex(OSError, "consumer failed"):
                await anext(batches)
        self.assertNotIn(StreamEventKind.RECONNECTING, events)

    async def test_mixed_batch_keeps_only_valid_recent_members(self) -> None:
        events: list[StreamEvent] = []
        streams = await self.open_streams(send_marks, on_event=events.append)
        async with asyncio.timeout(2), aclosing(streams.stream_mark_price_batches()) as batches:
            updates = await anext(batches)
        self.assertEqual([update.symbol for update in updates], ["BTCUSDT", "ETHUSDT"])
        self.assertIsNone(updates[0].funding_rate)
        self.assertEqual(
            [(event.reason, event.dropped) for event in events if event.kind is StreamEventKind.BAD_MESSAGE],
            [("invalid", 1), ("stale", 1)],
        )

    async def test_close_discards_buffered_marks(self) -> None:
        streams = await self.open_streams(send_marks)
        async with asyncio.timeout(2), aclosing(streams.stream_mark_prices()) as updates:
            self.assertEqual((await anext(updates)).symbol, "BTCUSDT")
            await streams.aclose()
            await streams.aclose()
            with self.assertRaises(StopAsyncIteration):
                await anext(updates)

    async def test_both_mark_feeds_distinguish_zero_missing_and_invalid_funding(self) -> None:
        async def send_rates(connection: ServerConnection) -> None:
            if connection.request is None:
                raise RuntimeError("Missing WebSocket request")
            channel = connection.request.path.removeprefix("/stream?streams=")
            row = mark("BTCUSDT")
            del row["r"]
            rates: list[JsonValue] = ["", None, 0, "0", False, [], "bad", "-0.012"]
            for data in [row, *({**row, "r": rate} for rate in rates)]:
                await connection.send(
                    FRAME.dump_json({"stream": channel, "data": [data] if channel == MARK_CHANNEL else data})
                )
            await connection.wait_closed()

        events: list[StreamEvent] = []
        streams = await self.open_streams(send_rates, on_event=events.append)
        expected = [None, None, None, Decimal(0), Decimal(0), Decimal("-0.012")]
        for feed in (streams.stream_mark_price(symbol="BTCUSDT"), streams.stream_mark_prices()):
            events.clear()
            async with asyncio.timeout(2), aclosing(feed) as updates:
                self.assertEqual([(await anext(updates)).funding_rate for _ in expected], expected)
            self.assertEqual(sum(event.dropped for event in events if event.reason == "invalid"), 3)

    async def test_kline_channel_outer_symbol_and_interval_must_agree(self) -> None:
        timestamp = current_milliseconds()

        async def send_candles(connection: ServerConnection) -> None:
            for symbol, inner, interval, offset in (
                ("ETHUSDT", "ETHUSDT", "1m", 0),
                ("BTCUSDT", "ETHUSDT", "1m", 0),
                ("BTCUSDT", "BTCUSDT", "1h", 0),
                ("BTCUSDT", "BTCUSDT", "1m", 0),
                ("BTCUSDT", "BTCUSDT", "1m", -1),
                ("BTCUSDT", "BTCUSDT", "1m", 1),
            ):
                now = timestamp + offset
                await connection.send(
                    FRAME.dump_json(
                        {
                            "stream": "btcusdt@kline_1m",
                            "data": {
                                "s": symbol,
                                "E": now,
                                "k": {
                                    "s": inner,
                                    "i": interval,
                                    "t": now,
                                    "T": now + 59_999,
                                    "o": "1",
                                    "h": "2",
                                    "l": "1",
                                    "c": "2",
                                    "v": "10",
                                    "q": "20",
                                    "n": 1,
                                    "V": "5",
                                    "Q": "10",
                                    "x": False,
                                },
                            },
                        }
                    )
                )
            await connection.wait_closed()

        events: list[StreamEvent] = []
        streams = await self.open_streams(send_candles, on_event=events.append)
        async with asyncio.timeout(2), aclosing(streams.stream_minute_klines(symbols=("BTCUSDT",))) as updates:
            candle = await anext(updates)
            following = await anext(updates)
        self.assertEqual(candle.kline.symbol, "BTCUSDT")
        self.assertEqual(candle.event_time_milliseconds, timestamp)
        self.assertEqual(following.event_time_milliseconds, timestamp + 1)
        self.assertEqual(sum(event.dropped for event in events), 4)
        self.assertEqual(events[-1].reason, "out_of_order")

    async def test_single_symbol_and_slow_consumer(self) -> None:
        paths: list[str] = []
        events: list[StreamEvent] = []

        async def send_one(connection: ServerConnection) -> None:
            if connection.request is None:
                raise RuntimeError("Missing WebSocket request")
            paths.append(connection.request.path)
            for symbol in ("ETHUSDT", "BTCUSDT", "BTCUSDT"):
                await connection.send(FRAME.dump_json({"stream": "btcusdt@markPrice@1s", "data": mark(symbol)}))
                if symbol == "BTCUSDT":
                    await asyncio.sleep(0.5)
            await connection.wait_closed()

        streams = await self.open_streams(send_one, on_event=events.append)
        async with asyncio.timeout(9), aclosing(streams.stream_mark_price(symbol="BTCUSDT")) as updates:
            self.assertEqual((await anext(updates)).symbol, "BTCUSDT")
            await asyncio.sleep(streams.configuration.mark_timeout_seconds + 0.1)
            self.assertEqual((await anext(updates)).symbol, "BTCUSDT")
        self.assertEqual(paths, ["/stream?streams=btcusdt@markPrice@1s"])
        self.assertEqual([event.kind for event in events], [StreamEventKind.BAD_MESSAGE, StreamEventKind.CONNECTED])

    async def test_all_channels_recover_on_the_first_valid_update(self) -> None:
        connections: Counter[str] = Counter()
        events: list[StreamEvent] = []

        async def send_and_disconnect(connection: ServerConnection) -> None:
            if connection.request is None:
                raise RuntimeError("Missing WebSocket request")
            channel = connection.request.path.removeprefix("/stream?streams=")
            connections[channel] += 1
            now = current_milliseconds()
            payloads: dict[str, JsonValue] = {
                MARK_CHANNEL: [mark("BTCUSDT")],
                "btcusdt@markPrice@1s": mark("BTCUSDT"),
                "!bookTicker": {"s": "BTCUSDT", "E": now, "b": "1", "B": "4", "a": "2", "A": "3"},
                "!forceOrder@arr": {
                    "E": now,
                    "o": {
                        "s": "BTCUSDT",
                        "S": "SELL",
                        "o": "LIMIT",
                        "p": "1",
                        "ap": "1",
                        "q": "1",
                        "z": "1",
                        "X": "FILLED",
                        "T": now,
                    },
                },
                "btcusdt@kline_1m": {
                    "s": "BTCUSDT",
                    "E": now,
                    "k": {
                        "s": "BTCUSDT",
                        "i": "1m",
                        "t": now,
                        "T": now + 59999,
                        "o": "1",
                        "h": "2",
                        "l": "1",
                        "c": "2",
                        "v": "10",
                        "q": "20",
                        "n": 1,
                        "V": "5",
                        "Q": "10",
                        "x": False,
                    },
                },
            }
            if connections[channel] > 1:
                await connection.send(b"invalid")
            await connection.send(FRAME.dump_json({"stream": channel, "data": payloads[channel]}))
            if connections[channel] == 1:
                await connection.close()
            else:
                await connection.wait_closed()

        async def receive_twice[Update](updates: AsyncGenerator[Update]) -> None:
            async with aclosing(updates):
                await anext(updates)
                await anext(updates)

        streams = await self.open_streams(send_and_disconnect, on_event=events.append)
        async with asyncio.timeout(12), asyncio.TaskGroup() as group:
            group.create_task(receive_twice(streams.stream_mark_price_batches()))
            group.create_task(receive_twice(streams.stream_mark_price(symbol="BTCUSDT")))
            group.create_task(receive_twice(streams.stream_book_tickers()))
            group.create_task(receive_twice(streams.stream_liquidations()))
            group.create_task(receive_twice(streams.stream_minute_klines(symbols=("BTCUSDT",))))
        self.assertEqual(sorted(connections.values()), [2] * 5)
        recovered = [event.channels for event in events if event.kind is StreamEventKind.RECOVERED]
        self.assertCountEqual(recovered, [(channel,) for channel in connections])
        for label, count in (("mark", 2), ("book_ticker", 1), ("kline", 1), ("liquidation", 1)):
            kinds = [event.kind for event in events if event.stream == label]
            self.assertEqual(kinds.count(StreamEventKind.CONNECTED), count)
            self.assertEqual(kinds.count(StreamEventKind.RECONNECTING), count)
            self.assertEqual(kinds.count(StreamEventKind.BAD_MESSAGE), count)
            self.assertEqual(kinds.count(StreamEventKind.RECOVERED), count)
            self.assertEqual(kinds[-1], StreamEventKind.RECOVERED)

    async def test_permanent_handshake_failure_propagates(self) -> None:
        async def deny(connection: ServerConnection, _request: Request) -> Response:
            return connection.respond(HTTPStatus.FORBIDDEN, "Denied")

        streams = await self.open_streams(send_marks, process_request=deny)
        async with asyncio.timeout(2), aclosing(streams.stream_mark_prices()) as updates:
            with self.assertRaises(InvalidStatus):
                await anext(updates)

    async def test_close_interrupts_reconnect_wait(self) -> None:
        waiting = asyncio.Event()

        async def disconnect(connection: ServerConnection) -> None:
            await connection.close()

        def observe(event: StreamEvent) -> None:
            if event.kind is StreamEventKind.RECONNECTING:
                waiting.set()

        streams = await self.open_streams(disconnect, on_event=observe, reconnect_seconds=3)
        async with asyncio.timeout(2), aclosing(streams.stream_mark_prices()) as updates:
            pending = asyncio.create_task(anext(updates))
            await waiting.wait()
            await streams.aclose()
            with self.assertRaises(StopAsyncIteration):
                await pending

    async def test_close_interrupts_an_opening_connection(self) -> None:
        opening = asyncio.Event()
        finish = asyncio.Event()

        async def hold_handshake(_connection: ServerConnection, _request: Request) -> None:
            opening.set()
            await finish.wait()

        streams = await self.open_streams(send_marks, process_request=hold_handshake)
        async with asyncio.timeout(2), aclosing(streams.stream_mark_prices()) as updates:
            pending = asyncio.create_task(anext(updates))
            try:
                await opening.wait()
                await streams.aclose()
                with self.assertRaises(StopAsyncIteration):
                    await pending
            finally:
                finish.set()


if __name__ == "__main__":
    unittest.main()
