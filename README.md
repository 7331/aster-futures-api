# Aster Futures API

An async Python 3.15+ library for [Aster Futures V3](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md).

Use `uv add --editable ../aster-futures-api/backend` from a neighboring Python project. Install `../aster-futures-api/backend[signing]` if you also need an account.

## Read market data

```python
from decimal import Decimal

from aster_futures_api.client import open_httpx_client
from aster_futures_api.market.models import OrderBookDepthQuery
from aster_futures_api.market.service import MarketAPI


async def best_bid(symbol: str) -> Decimal:
    async with open_httpx_client() as httpx_client:
        market = MarketAPI(httpx_client=httpx_client)
        order_book = await market.fetch_order_book_depth(query=OrderBookDepthQuery(symbol=symbol, limit=5))
        return order_book.bids[0][0]
```

Open the HTTPX client once for the lifetime of your application and pass it to the services you use. Keep market data on a public client. Account and order services share a signed client.

| Service | Operations |
| --- | --- |
| [market](backend/aster_futures_api/market/service.py) | Prices, marks, book tickers, depth, time, listings, aggregate trades, funding and candles |
| [streams](backend/aster_futures_api/streams/service.py) | One or all marks, best bids and asks, minute candles and liquidations |
| [account](backend/aster_futures_api/account/service.py) | Balances, positions, account fills, commission rates, leverage brackets, margin type and leverage |
| [orders](backend/aster_futures_api/orders/service.py) | Place, fetch by exchange or client ID, list open orders and cancel |

Simple lookups accept keywords such as `await market.fetch_price(symbol="BTCUSDT")`. Use `query=` for multi-field reads and `body=` for writes. Each method returns one reply or one page. Prices and quantities use `Decimal`.

Use `market.fetch_mark_price(symbol="BTCUSDT")` for the mark price and `market.fetch_book_ticker(symbol="BTCUSDT")` for the best bid and ask. `market.fetch_remaining_openable_notional(symbol="BTCUSDT", leverage=2)` says how many USDT all traders together can still open at that leverage; `-1` means there is no limit. For public market activity, use `market.fetch_aggregate_trades(query=...)`. For your account's fills, use `account.fetch_user_trades(query=UserTradesQuery(symbol="BTCUSDT", limit=50))`.

`fetch_exchange_information()` returns the exchange's listings and their filters. Check the filters for the contract you select before sizing an order. Applications own the rounding rules, exposure limits and treatment of missing filters.

## Follow a feed

```python
from contextlib import aclosing

from aster_futures_api.streams.models import MarkPriceUpdate
from aster_futures_api.streams.service import StreamsAPI


async def next_bitcoin_mark() -> MarkPriceUpdate:
    async with (
        aclosing(StreamsAPI()) as streams,
        aclosing(streams.stream_mark_price(symbol="BTCUSDT")) as marks,
    ):
        return await anext(marks)
```

Each iterator opens a WebSocket when first read. Use one iterator and distribute its updates to share a connection. Pass `configuration=StreamSettings(...)` to customize the following defaults and `on_event=` to receive [stream events](backend/aster_futures_api/streams/models.py).

| Feed | Idle time before reconnecting |
| --- | --- |
| `stream_mark_price(symbol=...)`, `stream_mark_prices()`, `stream_mark_price_batches()` | 5 seconds |
| `stream_book_tickers()` | 15 seconds |
| `stream_minute_klines(symbols=...)` | 120 seconds |
| `stream_liquidations()` | No idle deadline |

Transient disconnects trigger a retry after three seconds. Consecutive failures double the delay up to 30 seconds. Recovery starts with the first valid update. Marks, book tickers and candles discard timestamps older than the last accepted one for that symbol and subscription, including after reconnects. A grouped feed can still miss a symbol. Check individual timestamps and fill gaps separately.

## Read a signed account

```python
from aster_futures_api.account.models import Position
from aster_futures_api.account.service import AccountAPI
from aster_futures_api.client import Signer, open_httpx_client
from pydantic import SecretStr


async def positions(*, user_address: str, private_key: SecretStr) -> list[Position]:
    signer = Signer(user_address=user_address, private_key=private_key)
    async with open_httpx_client(signer=signer) as httpx_client:
        account = AccountAPI(httpx_client=httpx_client)
        return await account.fetch_all_positions()
```

Your application supplies the wallet address and the agent's private key. Use a single signer per trading session. Give `OrdersAPI(httpx_client=httpx_client)` the same signed client as `AccountAPI`. Use the signed client only for private V3 endpoints.

## Failures and retries

Each REST method calls `http_response.raise_for_status()`. A non-success status raises `httpx.HTTPStatusError` with the original response and headers. Pydantic checks the response fields. The application must compare symbols, IDs, times, quantities and execution terms with its own records before acting. Configure structlog in the application.

The public client retries transient GET failures up to three times after the first attempt. It surfaces 418 and 429 responses immediately. The signed client sends each request once.

**Check an uncertain order before submitting another.** Aster [documents that an HTTP 503 can follow successful execution](https://github.com/asterdex/api-docs/blob/master/V3%28Recommended%29/EN/aster-finance-futures-api-v3.md#general-api-information). Save the complete [order body](backend/aster_futures_api/orders/models.py), unique client order ID and submission time before sending. If the record must match the signing time exactly, set `nonce_microseconds` on the order body and save that value first.

Use `orders.fetch_order(query=ClientOrderQuery(symbol=symbol, client_order_id=client_order_id))` to compare the creation time and returned terms with the saved request. A missing order may appear later. A failed lookup leaves the outcome unknown. A canceled or expired order can include a partial fill. Check the executed quantity and average price before acting.

## Upgrading to 0.6

Use `OrderQuery(symbol=..., order_id=...)` for both `fetch_order(query=...)` and `cancel_order(body=...)`. It replaces `CancelOrderBody`. Check `order.status in FINAL_ORDER_STATUSES` from `aster_futures_api.enums` for terminal orders. Confirm the executed quantity and average price separately.

Use `AggregateTradesFromIDQuery` for ID pagination. Position replies use `PositionMarginType` with values `cross` and `isolated`. Margin changes still take `MarginType` with values `CROSSED` and `ISOLATED`.

Models ignore unknown fields. `OrdersAPI.place_order` formats prices and quantities in fixed point when building the exchange form. A standalone model dump can use exponent notation. Mark streams return `None` for missing, null or empty funding rates and preserve zero. Convert empty strings in stored prices to `None` before validating them directly.

## Upgrading from versions before 0.5

Replace the root `AsterAPI` with the services you use. Import them from the domain modules linked above. The client factory takes `timeout_seconds` and an optional `signer`. The V3 origin is fixed. WebSocket settings live in `streams.models.StreamSettings`.

Use `OrderQuery` or `ClientOrderQuery` with `fetch_order`. It returns an `Order`, as does `place_order`. Require a creation time when reconciling a lookup. `fetch_server_time()` returns milliseconds as an integer.

Import `UserTradesQuery` from `account.models`. Import `OrderBookDepthQuery`, `AggregateTradesQuery` and `AggregateTradesFromIDQuery` from `market.models`. For aggregate trades, start with a time interval and continue with `AggregateTradesFromIDQuery(symbol=symbol, from_aggregate_trade_id=last_trade.aggregate_trade_id + 1, limit=100)`.

## Development

```sh
uv sync --project backend --locked
uvx --from prek==0.6.2 prek install --scope repo
uvx --from prek==0.6.2 prek run --stage pre-push --all-files
```

The automated exchange checks use synthetic HTTP replies and local WebSocket servers. To exercise public market endpoints separately, run `uv run --project backend --locked python -m e2e.public_market`. Build the distribution with `uv build backend`. See [the design guide](BACKEND-API.md) for package boundaries.
