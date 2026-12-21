# Aster Futures API

An async Python 3.15+ client for [Aster Futures V3](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md). Read prices, market depth, trades, funding and candles without an account. Applications can opt into signed account and order services.

## Try it locally

Run from the repository root. The first three commands each print a JSON object. The last follows one contract until Ctrl+C, with a JSON object per line. Diagnostics go to stderr. All four commands use public data.

```sh
uv run --project backend --locked aster price BTCUSDT
uv run --project backend --locked aster mark ETHUSDT
uv run --project backend --locked aster book BTCUSDT
uv run --project backend --locked aster stream BTCUSDT
```

## Read market data in Python

Install the library from GitHub with `uv add "git+https://github.com/7331/aster-futures-api#subdirectory=backend"`. For a local checkout use `uv add --editable ../aster-futures-api/backend`. The `cli` extra installs Typer and uvloop. The `signing` extra installs eth-account.

```python
import asyncio
from contextlib import aclosing

from aster_futures_api import open_aster


async def read_bitcoin() -> None:
    async with open_aster() as market:
        quote = await market.get_price("BTCUSDT")
        rules = await market.get_symbol_rules(quote.symbol)
        print(quote.price, rules.price_tick_size)
        async with aclosing(market.stream_mark_price(quote.symbol)) as updates:
            mark = await anext(updates)
            print(mark.event_time_milliseconds, mark.mark_price)


asyncio.run(read_bitcoin())
```

Keep one session open for related operations. Each session owns its HTTP pool, subscriptions and cached data. Prices and quantities use `Decimal`. A missing funding rate is `None`. Times ending in `_milliseconds` are Unix milliseconds.

Use `get_book` for the top of the book, `get_order_book_depth` for multiple levels and `get_symbol` for a listing with its trading rules. Historical calls include `list_klines`, `list_mark_price_klines`, `list_aggregate_trades`, `list_aggregate_trades_from_id` and `list_funding_rates`. The [public market check](e2e/public_market.py) exercises these calls together.

To size a limit order, `rules.floor_quantity_for_notional(budget, price=price)` rounds down to the lot step. It can return zero. Compare it with `rules.get_minimum_limit_quantity(price=price)` and `rules.maximum_quantity`. If the minimum exceeds the budget, the application decides whether to skip. Use `floor_market_quantity` and the market limits for a market order.

## Follow streams

`market.stream_mark_price(symbol)` checks the contract over REST and subscribes to that symbol's one-second channel. Each iterator opens its own connection. Use one reader and distribute its updates in your application when several consumers need the same data.

| Method on `market.streams` | Output | Idle timeout |
| --- | --- | --- |
| `stream_mark_price_batches()` | One tuple of fresh marks per exchange batch | 5 seconds |
| `stream_mark_prices()` | One mark at a time from the batch feed | 5 seconds |
| `stream_book_tickers()` | Best bid and ask updates | 15 seconds |
| `stream_minute_klines(symbols)` | Minute candles for the requested symbols | 120 seconds |
| `stream_liquidations()` | Liquidation events | None, events can be infrequent |

A disconnect or idle feed triggers a reconnect. The delay starts at three seconds and doubles up to 30 seconds. The first valid update marks recovery. An application exception in a callback propagates to the caller. Closing the session stops its streams.

Pass a synchronous callback to `open_aster(on_stream_event=...)` for `CONNECTED`, `BAD_MESSAGE`, `STALLED`, `RECONNECTING` and `RECOVERED` events. A bad or stale mark is dropped individually. A healthy batch or grouped candle feed can still have a gap for one symbol. Check individual timestamps before acting. Reconnection does not replay missed updates.

## Signed accounts and order recovery

Use `async with open_aster_account(signer=signer, user_address=address) as services` with an injected `RequestSigner`. The optional `AsterRequestSigner` takes `private_key` as a Pydantic `SecretStr`. Your application owns credential storage and logging configuration. The command line has no account or order commands.

- `services.market` exposes the public methods above.
- `services.account` reads positions, balances, trades, fees and leverage brackets. `prepare_isolated_leverage` changes the account configuration and verifies the returned positions.
- `services.orders` accepts `MarketOrderRequest`, `LimitOrderRequest` or `TrailingStopOrderRequest` through `place_order`. It also supports lookup, open orders and cancellation.

**Persist a unique client order ID and submission time before sending.** A lost response can mean the order already executed. The client looks up the original ID and never resends the order automatically. If it raises `AsterOrderOutcomeUnknownError`, keep its symbol, client order ID and `sent_at_milliseconds`. Pass those to `services.orders.resolve_sent_order` on the next reconciliation pass.

| Result | Meaning |
| --- | --- |
| `EXECUTED` | A final order has a positive executed quantity and average price. This includes a partial fill followed by expiry or cancellation. |
| `NOT_FILLED` | A final order has no fill, or a fresh lookup confirmed absence after the acceptance window and visibility margin. |
| `UNRESOLVED` | The order can still change, its fill details are incomplete, or a missing order may still appear. Keep tracking the ID. |

A failed recovery lookup raises `AsterOrderOutcomeUnknownError`. A matching open limit order may still be resting. Check `is_settled`, `executed_quantity` and `average_price` before recording a final fill. A cancellation acknowledgement confirms identity and status. Read the resulting order for its final fill quantity.

## Errors and limits

HTTPX uses a 15-second timeout by default. Override it with `open_aster(timeout_seconds=5)`. Only transient failures on public REST reads get automatic retries, up to three attempts total. Signed requests are sent once. The client checks both HTTP status and the exchange code in the body.

`AsterApiError` exposes `status_code` and `error_code` when available. `AsterInputError` covers local input problems. Invalid typed request fields raise Pydantic `ValidationError`. `AsterRequestRejectedError` indicates an exchange refusal of that request. `AsterNotExecutedError` identifies an operation known to have had no effect. `AsterResponseError` signals inconsistent data, and `AsterUnavailableError` reports a transport or upstream failure.

`AsterRateLimitedError` includes a `kind` and `retry_after_seconds`. Check `market.limits.remaining_seconds` and `market.limits.used_weight_last_minute`. If multiple sessions run on the same event loop and share an IP quota, pass the same `RateLimits()` to each session explicitly.

## Migrating from 0.2

Version 0.3 changes public names and return types. Update imports and callers together.

| Previous use | Replacement |
| --- | --- |
| Manually constructed public and signed clients | `open_aster()` and `open_aster_account(...)` context managers |
| Filtering `stream_mark_prices()` for a single contract | `market.stream_mark_price(symbol)` |
| Separate symbol metadata and rule lookups | `market.get_symbol(symbol)` and its `rules` field |
| Separate order methods with loose arguments | `services.orders.place_order(request)` |
| Treating a filled status as the only evidence of execution | `SentOrderOutcome.EXECUTED` and the actual executed quantity |
| `InvalidSymbolError` and per-code exception classes | `AsterInputError` for local checks, `error_code` or `RateLimitKind` for exchange responses |
| Mutable cached lists and float stream values | Immutable snapshots and decimal amounts |

## Checks

```sh
uv sync --project backend --locked
uvx --from prek==0.6.2 prek install --scope repo
uvx --from prek==0.6.2 prek run --stage pre-push --all-files
```

The automated exchange tests use synthetic HTTP replies and local WebSocket servers. To check the live public feeds separately, run `uv run --project backend --locked python -m e2e.public_market`. Build a wheel with `uv build backend --wheel`. See [the design guide](BACKEND-API.md) for package boundaries and checks.
