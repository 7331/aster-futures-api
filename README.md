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

Open one session for the application's lifetime when calling several endpoints. The context manager closes its HTTPX connection pool and WebSocket connections on exit. Applications that already own an HTTPX client can create `AsterAPI(httpx_client=client)` from `aster_futures_api.service`. Set the client's base URL to `ASTER_FUTURES_URL`. On shutdown, call `await aster.streams.aclose()` and close your own client.

## Find an endpoint

| Service | Operations |
| --- | --- |
| [market](backend/aster_futures_api/market/service.py) | Prices, marks, book tickers, depth, time, listings, aggregate trades, funding and candles |
| [streams](backend/aster_futures_api/streams/service.py) | One or all marks, best bids and asks, minute candles and liquidations |
| [account](backend/aster_futures_api/account/service.py) | Balances, positions, trades, commission rates, leverage brackets, margin type and leverage |
| [orders](backend/aster_futures_api/orders/service.py) | Place, fetch by exchange or client ID, list open orders and cancel |

A simple lookup takes a keyword such as `symbol=`. Pass a model as `query=` for a multi-field read or `body=` for a write. Each call returns one response or one page. The application controls pagination, caching and structlog configuration.

```python
from aster_futures_api.market.models import DepthQuery, OrderBookDepth, SymbolRules
from aster_futures_api.service import AsterAPI


async def bitcoin_rules(aster: AsterAPI) -> SymbolRules:
    listings = await aster.market.fetch_exchange_information()
    return listings.get_symbol(symbol="BTCUSDT").rules


async def bitcoin_depth(aster: AsterAPI) -> OrderBookDepth:
    query = DepthQuery(symbol="BTCUSDT", limit=20)
    return await aster.market.fetch_order_book_depth(query=query)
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

Install the `signing` extra with `uv add --editable '../aster-futures-api/backend[signing]'`. Load the user address and signing key in your application. If you also supply `agent_address`, the session checks it against the key before sending a request. Only the account and order services receive the signing function.

```python
from aster_futures_api.account.models import AsterCredentials, Position
from aster_futures_api.lifespan import open_aster
from pydantic import SecretStr


async def positions(*, user_address: str, private_key: SecretStr) -> list[Position]:
    credentials = AsterCredentials(user_address=user_address, private_key=private_key)
    async with open_aster(credentials=credentials) as aster:
        return await aster.account.fetch_positions()
```

## Failures and retries

Every REST method calls `response.raise_for_status()`. A failed HTTP status raises `httpx.HTTPStatusError` with the original response, including headers such as `Retry-After`. Transport failures propagate as `httpx.RequestError`. Invalid data, including an error code in an HTTP 200 response, raises `ValueError` or its subclass `pydantic.ValidationError`.

`open_aster` gives a public GET up to three attempts for transient transport errors and 5xx responses. Signed operations have one attempt. Applications decide when to resume after a rate limit. Keep raw request bodies, request extensions, response data and validation inputs out of logs.

**Reconcile an uncertain submission before placing another order.** Aster [documents that an HTTP 503 can follow successful execution](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md#general-api-information). Give each submission a unique client order ID and save the complete [order request](backend/aster_futures_api/orders/models.py). Pass a synchronous callback to `aster.orders.place_order(body=request, on_signed=save_time)` to persist the signing time in milliseconds before transmission. If the callback raises, the request stays local.

After a timeout, an uncertain response or an invalid acknowledgement, keep the request and its timestamp. Look up the original client order ID and verify the returned terms.

```python
from aster_futures_api.orders.models import ClientOrderQuery, NewOrder, PlacedOrder
from aster_futures_api.service import AsterAPI


async def verify_order(aster: AsterAPI, *, request: NewOrder, sent_at_milliseconds: int) -> PlacedOrder:
    query = ClientOrderQuery(symbol=request.symbol, client_order_id=request.client_order_id)
    order = await aster.orders.fetch_order_by_client_id(query=query)
    order.require_lookup(order=request, sent_at_milliseconds=sent_at_milliseconds)
    return order
```

A missing order can appear later. A failed lookup leaves the outcome unknown. The application owns reconciliation and settlement polling. A cancellation or expiry can include a partial fill. Check `is_settled`, `executed_quantity` and `average_price` before counting it.

## Upgrading from 0.3

Import `open_aster` from `aster_futures_api.lifespan`, `AsterAPI` from `aster_futures_api.service` and models from the domain that owns them. Package markers are empty. Version 0.4 removes the CLI and the SDK exception hierarchy.

| Previous call | Current call |
| --- | --- |
| `open_aster_account(...)` | `open_aster(credentials=credentials)` |
| `market.get_price(symbol)` | `aster.market.fetch_price(symbol=symbol)` |
| `market.get_symbol_rules(symbol)` | `(await aster.market.fetch_exchange_information()).get_symbol(symbol=symbol).rules` |
| `market.stream_mark_price(symbol)` | `aster.streams.stream_mark_price(symbol=symbol)` |
| `account.list_positions()` | `aster.account.fetch_positions()` |
| `orders.get_order(symbol, order_id=...)` | `aster.orders.fetch_order(query=OrderQuery(symbol=symbol, order_id=order_id))` |
| `orders.resolve_sent_order(...)` | Application lookup, original request comparison and settlement policy |

## Development

```sh
uv sync --project backend --locked
uvx --from prek==0.6.2 prek install --scope repo
uvx --from prek==0.6.2 prek run --stage pre-push --all-files
```

The automated exchange checks use synthetic HTTP replies and local WebSocket servers. To exercise public market endpoints separately, run `uv run --project backend --locked python -m e2e.public_market`. Build the distribution with `uv build backend`. See [the design guide](BACKEND-API.md) for package boundaries.
