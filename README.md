# Aster Futures API

An async Python 3.15+ library for [Aster Futures V3](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md). One session gives you market data, WebSocket streams and optional signed access to balances, positions and orders.

## Read a price

From a project next to this checkout, install the library with `uv add --editable ../aster-futures-api/backend`. Run the following in your application's event loop.

```python
from decimal import Decimal

from aster_futures_api.lifespan import open_aster


async def bitcoin_price() -> Decimal:
    async with open_aster() as aster:
        quote = await aster.market.fetch_price(symbol="BTCUSDT")
        return quote.price
```

Open one session for the application's lifetime when calling several endpoints. The context manager closes its HTTPX connection pool and WebSocket connections on exit. Applications that already own an HTTPX client can create `AsterAPI(httpx_client=client)` from `aster_futures_api.service`. Set the client's base URL to `ASTER_FUTURES_URL`. The caller owns that client and closes `await aster.streams.close()` on shutdown.

## Find an endpoint

| Service | Operations |
| --- | --- |
| [market](backend/aster_futures_api/market/service.py) | Prices, marks, book tickers, depth, time, listings, aggregate trades, funding and candles |
| [streams](backend/aster_futures_api/streams/service.py) | One or all marks, best bids and asks, minute candles and liquidations |
| [account](backend/aster_futures_api/account/service.py) | Balances, positions, trades, commission rates, leverage brackets, margin type and leverage |
| [orders](backend/aster_futures_api/orders/service.py) | Place, fetch, find by client ID, list open orders and cancel |

Use keyword arguments. Each REST method requests one endpoint or one page. Your application chooses how long to keep a result, when to request another page and how to combine calls. Configure structlog in your application.

```python
from aster_futures_api.market.models import SymbolRules
from aster_futures_api.service import AsterAPI


async def bitcoin_rules(aster: AsterAPI) -> SymbolRules:
    listings = await aster.market.fetch_exchange_information()
    return listings.get_symbol(symbol="BTCUSDT").rules
```

Prices and quantities use `Decimal`. For a limit order, `rules.floor_quantity_for_notional(budget, price=limit_price)` rounds down to the lot step. It can return zero. Compare that result with `rules.get_minimum_limit_quantity(price=limit_price)` and `rules.maximum_quantity` before submitting.

## Follow a feed

```python
from contextlib import aclosing

from aster_futures_api.lifespan import open_aster
from aster_futures_api.streams.models import MarkPriceUpdate


async def next_bitcoin_mark() -> MarkPriceUpdate:
    async with open_aster() as aster:
        async with aclosing(aster.streams.stream_mark_price(symbol="BTCUSDT")) as marks:
            return await anext(marks)
```

Each iterator starts a connection when consumed. For several readers, distribute the updates from a single iterator in your application.

| Method on `aster.streams` | Time without a valid update before reconnecting |
| --- | --- |
| `stream_mark_price(symbol=...)`, `stream_mark_prices()`, `stream_mark_price_batches()` | 5 seconds |
| `stream_book_tickers()` | 15 seconds |
| `stream_minute_klines(symbols=...)` | 120 seconds |
| `stream_liquidations()` | No idle deadline because events can be infrequent |

Transient disconnects trigger a reconnect after three seconds. Consecutive failures double the wait up to 30 seconds. The first valid update marks recovery. A grouped feed can still miss a particular symbol. Check individual timestamps and fill gaps from historical data as needed.

Pass a synchronous `on_stream_event` callback to `open_aster` to receive [events](backend/aster_futures_api/streams/models.py) with their subscribed channels, reason and dropped count. Exceptions in your callback propagate to the consumer. Cancel the consumer or close the session to stop reconnecting.

## Use a signed account

Supply a [request signer](backend/aster_futures_api/account/authentication.py) and the account's user address together. The built-in `AsterRequestSigner(private_key=...)` accepts a Pydantic `SecretStr` and needs the optional `signing` extra. Applications own credential storage.

```python
from aster_futures_api.account.authentication import RequestSigner
from aster_futures_api.account.models import Position
from aster_futures_api.lifespan import open_aster


async def positions(*, signer: RequestSigner, user_address: str) -> list[Position]:
    async with open_aster(signer=signer, user_address=user_address) as aster:
        return await aster.account.fetch_positions()
```

**Handle an uncertain submission before placing another order.** Use a unique client order ID and save the complete [order request](backend/aster_futures_api/orders/models.py). Pass a synchronous `on_signed` callback to `aster.orders.place_order(order=request, on_signed=...)` to persist the signing time in milliseconds before transmission. A callback failure prevents the send.

Aster [documents that an HTTP 503 can follow successful execution](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md#general-api-information). On `AsterOrderOutcomeUnknownError`, keep the original ID, request and timestamp. Use `aster.orders.find_order_by_client_id(symbol=..., client_order_id=...)` and check a returned order with `order.require_lookup(order=request, sent_at_milliseconds=...)`. A missing order can appear later. A failed lookup leaves the outcome unknown. The library sends once and leaves reconciliation and settlement polling to the application.

A final cancellation or expiry can include a partial fill. Check `is_settled`, `executed_quantity` and `average_price` before counting it. Submissions use a signed ten-second nonce window.

## Failures and retries

Transient public reads have up to three attempts. Signed operations have one attempt. Aster can report an exchange error in an HTTP 200 response.

- `ValueError` covers invalid arguments and invalid response data, including Pydantic validation failures.
- `AsterApiError` carries the HTTP status and exchange code when available. `AsterUnavailableError` signals an unavailable or uncertain response.
- `AsterRateLimitedError` carries a scope and a retry delay. A host block affects the whole session. An order limit allows reads and cancellations.
- `AsterOrderOutcomeUnknownError` carries the submission identity and underlying failure. Handle it before a general `AsterApiError`.

HTTP failures are defined in [responses.py](backend/aster_futures_api/responses.py). Submission failures are defined in [orders/service.py](backend/aster_futures_api/orders/service.py).

## Upgrading from 0.3

Import `open_aster` from `aster_futures_api.lifespan`, `AsterAPI` from `aster_futures_api.service` and models from the domain that owns them. The package root has no exports. Command entry points have been removed.

| Previous call | Current call |
| --- | --- |
| `open_aster_account(...)` | `open_aster(signer=..., user_address=...)` |
| `market.get_price(symbol)` | `aster.market.fetch_price(symbol=symbol)` |
| `market.get_symbol_rules(symbol)` | `(await aster.market.fetch_exchange_information()).get_symbol(symbol=symbol).rules` |
| `market.stream_mark_price(symbol)` | `aster.streams.stream_mark_price(symbol=symbol)` |
| `account.list_positions()` | `aster.account.fetch_positions()` |
| `orders.get_order(symbol, order_id=...)` | `aster.orders.fetch_order(symbol=symbol, order_id=...)` |
| `orders.resolve_sent_order(...)` | Application lookup, original request comparison and settlement policy |

## Development

```sh
uv sync --project backend --locked
uvx --from prek==0.6.2 prek install --scope repo
uvx --from prek==0.6.2 prek run --stage pre-push --all-files
```

The automated exchange checks use synthetic HTTP replies and local WebSocket servers. To exercise public market endpoints separately, run `uv run --project backend --locked python -m e2e.public_market`. Build the distribution with `uv build backend`. See [the design guide](BACKEND-API.md) for package boundaries.
