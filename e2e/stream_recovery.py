import asyncio
from collections import Counter
from contextlib import aclosing, suppress
from datetime import UTC, datetime

from aster_futures_api.streams.enums import StreamEventKind
from aster_futures_api.streams.models import StreamEvent, StreamSettings
from aster_futures_api.streams.service import StreamsAPI
import structlog
import uvloop
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosedOK

log = structlog.get_logger(__name__)
RECOVERY_COUNT = 4
STALL_COUNT = 2


def mark_message(event_milliseconds: int) -> str:
    return (
        '{"stream":"!markPrice@arr@1s","data":[{"s":"BTCUSDT","p":"12.34","i":"12.31",'
        '"r":"0.001","T":0,"E":' + str(event_milliseconds) + "}]}"
    )


async def exercise_recovery() -> None:
    connections = 0
    events: list[StreamEvent] = []
    closed = asyncio.Event()

    async def send_marks(connection: ServerConnection) -> None:
        nonlocal connections
        connections += 1
        if connection.request is None or connection.request.path != "/stream?streams=!markPrice@arr@1s":
            raise RuntimeError("The client subscribed to the wrong channel")
        await connection.send(mark_message(round(datetime.now(UTC).timestamp() * 1_000)))
        match connections:
            case 1:
                await connection.close()
            case 2:
                await asyncio.sleep(0.1)
                connection.transport.abort()
            case 3:
                await connection.wait_closed()
            case 4:
                # The idle timeout closes the connection while this peer is still sending bad frames.
                with suppress(ConnectionClosedOK):
                    while connection.close_code is None:
                        await connection.send(b"invalid")
                        await connection.send('{"stream":"!markPrice@arr@1s","data":[]}')
                        await connection.send(mark_message(1))
                        await asyncio.sleep(0.25)
            case _:
                await connection.wait_closed()
                closed.set()

    async with asyncio.timeout(45), serve(send_marks, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        url = f"ws://127.0.0.1:{port}/stream?streams="
        configuration = StreamSettings(stream_url=url, mark_timeout_seconds=1, reconnect_seconds=0)
        async with (
            aclosing(StreamsAPI(configuration=configuration, on_event=events.append)) as streams,
            aclosing(streams.stream_mark_prices()) as marks,
        ):
            for expected_connection in range(1, RECOVERY_COUNT + 2):
                mark = await anext(marks)
                if connections != expected_connection or mark.symbol != "BTCUSDT" or mark.event_time_milliseconds == 1:
                    raise RuntimeError("Expected one fresh mark per connection")
        await closed.wait()

    verify_events(events, connections=connections)


def verify_events(events: list[StreamEvent], *, connections: int) -> None:
    counts = Counter(event.kind for event in events)
    if counts[StreamEventKind.RECOVERED] != RECOVERY_COUNT or counts[StreamEventKind.RECONNECTING] != RECOVERY_COUNT:
        raise RuntimeError("Expected recovery after each connection failure")
    if counts[StreamEventKind.STALLED] != STALL_COUNT or not counts[StreamEventKind.BAD_MESSAGE]:
        raise RuntimeError("Missing stall or invalid message reports")
    log.info("stream_recovery_verified", connections=connections, counts=dict(counts))


if __name__ == "__main__":
    uvloop.run(exercise_recovery())
