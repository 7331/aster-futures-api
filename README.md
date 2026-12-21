# Aster Futures API

Async Python 3.15 client for Aster Futures V3. It reads public quotes and streams without credentials. Applications supply their own account settings when using the optional signed client.

## Try it locally

From the repository root, run any of the following commands. The first three print one JSON object. The last follows one contract until Ctrl+C, with one JSON object per line. Diagnostics go to stderr.

```sh
uv run --project backend aster price BTCUSDT
uv run --project backend aster mark ETHUSDT
uv run --project backend aster book BTCUSDT
uv run --project backend aster stream BTCUSDT
```

## Use it in another application

From your application's directory, install the Python package from the repository's `backend` directory.

```sh
uv add "git+https://github.com/7331/aster-futures-api#subdirectory=backend"
```

Add the `cli` extra for the `aster` command or the `signing` extra for wallet signing. To develop against a local checkout, use `uv add --editable ../aster-futures-api/backend`. To build a wheel from this repository, run `uv build backend`.

```python
import asyncio

from aster_futures_api import open_aster


async def follow_market() -> None:
    async with open_aster() as aster:
        price = await aster.get_price("BTCUSDT")
        book = await aster.get_book("ETHUSDT")
        print(price.price, book.bid_price, book.ask_price)
        async for mark in aster.stream_mark_prices():
            if mark.symbol == "BTCUSDT":
                print(mark.event_time_milliseconds, mark.mark_price)


asyncio.run(follow_market())
```

`get_price` returns the last trade. `get_mark` returns the mark, index, funding rate and next funding time. `get_book` returns bid and ask prices and sizes. These quotes and streamed mark prices use Python `Decimal` values serialized as strings. Exchange timestamps are Unix milliseconds.

Each stream iterator opens a separate WebSocket. Consume it promptly. Use `contextlib.aclosing` around an iterator if you break out of a loop while keeping the service open. Leaving `open_aster()` closes its streams and releases its HTTP client. Separate scripts need a shared publisher or storage layer to share one connection.

## What happens during an outage

| Iterator | Returns | Time without a valid message before reconnecting |
| --- | --- | --- |
| `stream_mark_prices()` | One mark at a time across all contracts | 5 seconds |
| `stream_mark_price_batches()` | One validated list per all-contract mark message | 5 seconds |
| `stream_book_tickers()` | Bid and ask updates across all contracts | 15 seconds |
| `stream_minute_klines(("BTCUSDT", "ETHUSDT"))` | Candle updates for the requested symbols, including open candles | 120 seconds per connection |
| `stream_liquidations()` | Liquidation events | Transport heartbeat only, since long quiet periods are normal |

An unexpected disconnect or a clean server close triggers a new subscription to the same channels. The delay starts at three seconds and doubles to a maximum of 30 seconds if attempts fail before valid data arrives. A valid message resets the delay. Invalid frames are skipped and counted. Empty mark batches and marks more than five seconds from the local clock do not keep the connection healthy. Keep the host clock synchronized.

The client emits `stream_connected`, `stream_message_unreadable`, `stream_stalled`, `stream_reconnecting` and `stream_recovered` through structlog. The application controls the output. For counters or alerts, pass a synchronous callback to `open_aster(on_stream_event=...)` and inspect the `StreamEvent` fields `stream`, `kind` and `reason`. The client reports recovery after the first valid message. Cancellation and application errors propagate to the caller. Reconnection cannot replay missed ticks. Check each symbol's timestamp before using a cached price.

## REST and signed calls

Public reads use HTTPX with a default 15-second timeout, adjustable with `open_aster(timeout_seconds=5)`. Transient transport errors and upstream failures get up to three attempts with backoff. HTTP status and exchange error codes are checked separately, including errors inside HTTP 200 responses.

- `InvalidSymbolError` indicates blank or multiword input. `AsterRequestRejectedError` covers exchange rejections.
- `AsterResponseError` covers unexpected redirects, malformed public responses and mismatched quote symbols.
- `AsterRateLimitedError` includes `retry_after_seconds`. Calls during an active host cooldown fail locally. `AsterIpBannedError` specializes this for bans.
- Catch `AsterApiError` for exchange and transport failures after handling any specific cases above.

`AsterMarketClient` exposes additional public endpoints. Use `aggregate_trades` to read trades in a time window and `aggregate_trades_from_id` to continue from a specific aggregate trade ID. Pass the last ID plus one to start the next page. Both methods return `AggregateTrade` records.

`AsterClient` adds signed calls and requires an explicit signer, user address, base URL and timeout. Close these clients with `await client.close()`. The CLI only reads public data. The signed client never automatically resends an order after a lost response. It queries the original client order ID and raises `AsterOrderOutcomeUnknownError` if it cannot establish the result. Reconcile that ID before considering another order.

See the Aster [market data reference](https://github.com/asterdex/aster-skills-hub/blob/main/skills/aster-api-market-data-v3/SKILL.md) and [WebSocket reference](https://github.com/asterdex/aster-skills-hub/blob/main/skills/aster-api-websocket-v3/SKILL.md).

## Manual checks

Run these from the repository root. The first uses public Aster endpoints. The second runs a temporary loopback WebSocket server and exercises normal closure, abrupt loss, silence, invalid data and recovery. Both exit on completion and require no keys.

```sh
uv run --project backend python e2e/public_market.py
uv run --project backend python e2e/stream_recovery.py
```
