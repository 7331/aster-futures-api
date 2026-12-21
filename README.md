# Aster Futures API

An async Python 3.15+ library for [Aster Futures V3](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md).

Use `uv add --editable ../aster-futures-api/backend` from a neighboring Python project. Install `../aster-futures-api/backend[signing]` if you also need an account.

## Read market data

```python
from decimal import Decimal

from aster_futures_api.client import open_aster_api_httpx_client
from aster_futures_api.configuration import AsterAPIConfiguration
from aster_futures_api.market.models import AsterDepthQuery
from aster_futures_api.service import AsterAPI


async def best_bid(symbol: str) -> Decimal:
    configuration = AsterAPIConfiguration()
    async with open_aster_api_httpx_client(configuration=configuration) as client:
        aster = AsterAPI(httpx_client=client)
        query = AsterDepthQuery(symbol=symbol, limit=5)
        depth = await aster.market.fetch_order_book_depth(query=query)
        return depth.bids[0][0]
```

Keep one client open across calls. The factory yields an `httpx.AsyncClient` and closes it on exit. If your application already has a client, pass it to `AsterAPI(httpx_client=client)` with the exchange base URL configured. The application owns that client's lifetime, authentication and retry policy.

| Service | Operations |
| --- | --- |
| [market](backend/aster_futures_api/market/service.py) | Prices, marks, book tickers, depth, time, listings, aggregate trades, funding and candles |
| [streams](backend/aster_futures_api/streams/service.py) | One or all marks, best bids and asks, minute candles and liquidations |
| [account](backend/aster_futures_api/account/service.py) | Balances, positions, trades, commission rates, leverage brackets, margin type and leverage |
| [orders](backend/aster_futures_api/orders/service.py) | Place, fetch by exchange or client ID, list open orders and cancel |

Simple lookups accept keywords such as `await aster.market.fetch_price(symbol="BTCUSDT")`. Use `query=` for multi-field reads and `body=` for writes. Each method returns one reply or one page. Prices and quantities use `Decimal`.

`fetch_exchange_information()` returns the exchange's listings and their filters. Check the filters for the contract you select before sizing an order. Applications own the rounding rules, exposure limits and treatment of missing filters.

## Follow a feed

```python
from contextlib import aclosing

from aster_futures_api.streams.models import AsterMarkPriceUpdate
from aster_futures_api.streams.service import AsterStreamsAPI


async def next_bitcoin_mark() -> AsterMarkPriceUpdate:
    async with (
        aclosing(AsterStreamsAPI()) as streams,
        aclosing(streams.stream_mark_price(symbol="BTCUSDT")) as marks,
    ):
        return await anext(marks)
```

Each iterator opens a WebSocket when first read. Use one iterator and distribute its updates to share a connection. Pass `configuration=AsterStreamConfiguration(...)` to customize the following defaults and `on_event=` to receive [stream events](backend/aster_futures_api/streams/models.py).

| Feed | Idle time before reconnecting |
| --- | --- |
| `stream_mark_price(symbol=...)`, `stream_mark_prices()`, `stream_mark_price_batches()` | 5 seconds |
| `stream_book_tickers()` | 15 seconds |
| `stream_minute_klines(symbols=...)` | 120 seconds |
| `stream_liquidations()` | No idle deadline |

Transient disconnects trigger a retry after three seconds. Consecutive failures double the delay up to 30 seconds. Recovery starts with the first valid update. Marks, book tickers and candles discard timestamps older than the last accepted one for that symbol and subscription, including after reconnects. A grouped feed can still miss a symbol. Check individual timestamps and fill gaps separately.

## Read a signed account

```python
from aster_futures_api.account.models import AsterPosition
from aster_futures_api.client import open_aster_api_httpx_client
from aster_futures_api.configuration import AsterAPIConfiguration, AsterCredentials
from aster_futures_api.service import AsterAPI


async def positions(credentials: AsterCredentials) -> list[AsterPosition]:
    configuration = AsterAPIConfiguration(credentials=credentials)
    async with open_aster_api_httpx_client(configuration=configuration) as client:
        aster = AsterAPI(httpx_client=client)
        return await aster.account.fetch_positions()
```

Load `user_address` and `private_key` in your application. Pass the key as a Pydantic `SecretStr`. If you include `agent_address`, the signer checks that it matches the key. Market methods remain public in a signed session. Account and order methods need authentication.

## Failures and retries

Each REST method calls `response.raise_for_status()`. HTTPX retains the original response and rate-limit headers on `httpx.HTTPStatusError`. Pydantic rejects malformed replies, mismatched identifiers and exchange errors returned in successful HTTP responses. Configure structlog in your application.

The factory retries eligible public GET failures up to three times after the first attempt. It surfaces 418 and 429 responses immediately. Signed reads and writes have no automatic retries.

**Check an uncertain order before submitting another.** Aster [documents that an HTTP 503 can follow successful execution](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md#general-api-information). Save the complete [order body](backend/aster_futures_api/orders/models.py), unique client order ID and submission time before sending. If the record must match the signing time exactly, set `nonce_microseconds` on the order body and save that value first.

Use `fetch_order_by_client_id(query=AsterClientOrderQuery(...))` to compare the creation time and returned terms with the saved request. A missing order may appear later. A failed lookup leaves the outcome unknown. A canceled or expired order can include a partial fill. Check the executed quantity and average price before acting.

## Upgrading from 0.3

Version 0.4 removes the CLI and custom SDK exceptions. Import models from their domain and build `AsterAPI` with an HTTPX client. Open `AsterStreamsAPI` separately for feeds. Move pagination, symbol selection, sizing, order persistence and reconciliation into the application.

## Development

```sh
uv sync --project backend --locked
uvx --from prek==0.6.2 prek install --scope repo
uvx --from prek==0.6.2 prek run --stage pre-push --all-files
```

The automated exchange checks use synthetic HTTP replies and local WebSocket servers. To exercise public market endpoints separately, run `uv run --project backend --locked python -m e2e.public_market`. Build the distribution with `uv build backend`. See [the design guide](BACKEND-API.md) for package boundaries.
