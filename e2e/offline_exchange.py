import asyncio
from collections import deque
from decimal import Decimal
from secrets import token_hex
from typing import override
import unittest
from urllib.parse import parse_qs

from aster_futures_api.client import Signer, open_httpx_client
from aster_futures_api.enums import KlineInterval, OrderSide, PositionSide
from aster_futures_api.market.models import (
    AggregateTradesQuery,
    FundingRatesQuery,
    KlinesQuery,
    OrderBookDepthQuery,
)
from aster_futures_api.market.service import MarketAPI
from aster_futures_api.orders.enums import TimeInForce, WorkingType
from aster_futures_api.orders.models import (
    CancelOrderBody,
    LimitOrderBody,
    OrderQuery,
    TrailingStopOrderBody,
)
from aster_futures_api.orders.service import OrdersAPI
from aster_futures_api.streams.models import StreamSettings
from aster_futures_api.streams.service import StreamsAPI
import httpx
from pydantic import SecretStr, WebsocketUrl

ADDRESS = "0x" + "0" * 40
SYMBOL = "TESTUSDT"
SENT = 1_700_000_000_000
ORDER = LimitOrderBody(
    symbol=" testusdt ",
    side=OrderSide.BUY,
    position_side=PositionSide.LONG,
    price=Decimal(10),
    quantity=Decimal(1),
    time_in_force=TimeInForce.IMMEDIATE_OR_CANCEL,
    client_order_id="test-order",
)


def order_reply(**changes: object) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "symbol": SYMBOL,
            "orderId": 7,
            "clientOrderId": ORDER.client_order_id,
            "side": "BUY",
            "positionSide": "LONG",
            "origQty": "1",
            "type": "LIMIT",
            "timeInForce": "IOC",
            "price": "10",
            "executedQty": "1",
            "avgPrice": "10",
            "status": "FILLED",
            "time": SENT,
            **changes,
        },
    )


class OfflineExchange(unittest.IsolatedAsyncioTestCase):
    @override
    async def asyncSetUp(self) -> None:
        self.replies: deque[httpx.Response] = deque()
        self.next_failure: httpx.RequestError | None = None
        self.calls: list[str] = []
        self.queries: list[dict[str, list[str]]] = []
        signer = Signer(user_address=ADDRESS, private_key=SecretStr(token_hex(32)))
        client = await self.enterAsyncContext(open_httpx_client(transport=httpx.MockTransport(self.respond)))
        signed_client = await self.enterAsyncContext(
            open_httpx_client(signer=signer, transport=httpx.MockTransport(self.respond))
        )
        self.orders = OrdersAPI(httpx_client=signed_client)
        self.market = MarketAPI(httpx_client=client)

    async def respond(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        target: bytes = request.extensions.get("target", request.url.raw_path)
        data = target.partition(b"?")[2] if request.method == "GET" else request.content
        self.queries.append(parse_qs(data.decode()))
        await asyncio.sleep(0)
        if failure := self.next_failure:
            self.next_failure = None
            raise failure
        return self.replies.popleft()

    async def test_cancellation_requires_a_canceled_order(self) -> None:
        for reply in (httpx.Response(200, json={}), order_reply()):
            self.replies.append(reply)
            with self.assertRaises(ValueError):
                await self.orders.cancel_order(body=CancelOrderBody(symbol=SYMBOL, order_id=7))
        self.replies.append(order_reply(status="CANCELED"))
        self.assertEqual((await self.orders.cancel_order(body=CancelOrderBody(symbol=SYMBOL, order_id=7))).order_id, 7)

    async def test_no_post_retry_and_no_signed_query_in_diagnostics(self) -> None:
        self.replies.extend([httpx.Response(400, json={"code": -5022, "msg": "offline-marker"}), order_reply()])
        with self.assertLogs("httpx", level="INFO") as logs:
            with self.assertRaises(httpx.HTTPStatusError) as rejected:
                await self.orders.place_order(body=ORDER)
            self.assertEqual(self.calls, ["POST /fapi/v3/order"])
            await self.orders.fetch_order(query=OrderQuery(symbol=SYMBOL, order_id=7))
        self.assertEqual(rejected.exception.response.json()["code"], -5022)
        self.assertEqual(self.queries[0]["nonceWindow"], ["10000"])
        self.assertEqual(self.queries[0]["type"], ["LIMIT"])
        self.assertTrue(self.queries[1]["signature"][0].startswith("0x"))
        for marker in ("offline-marker", "signature=", "nonce=", "user="):
            self.assertNotIn(marker, repr(rejected.exception) + str(logs.output))

    async def test_transient_public_reads_retry_with_a_bound(self) -> None:
        self.next_failure = httpx.ConnectError("unavailable")
        self.replies.extend([httpx.Response(502), httpx.Response(503), httpx.Response(503)])
        with self.assertRaises(httpx.HTTPStatusError):
            await self.market.fetch_price(symbol=SYMBOL)
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"] * 4)

    async def test_bad_public_data_and_permanent_refusals_do_not_retry(self) -> None:
        for error, reply in (
            (ValueError, httpx.Response(200, json={"code": -1022})),
            (httpx.HTTPStatusError, httpx.Response(400, json={"code": "-1121"})),
            (httpx.HTTPStatusError, httpx.Response(400, json={"code": -4227})),
            (httpx.HTTPStatusError, httpx.Response(302)),
            (ValueError, httpx.Response(200, json={"symbol": SYMBOL, "time": SENT, "price": "NaN"})),
            (
                ValueError,
                httpx.Response(200, json={"symbol": SYMBOL, "time": SENT, "price": "1", "code": True}),
            ),
            (ValueError, httpx.Response(200, json={"symbol": SYMBOL, "time": SENT, "price": "1", "code": "?"})),
        ):
            self.calls.clear()
            self.replies.append(reply)
            with self.assertRaises(error):
                await self.market.fetch_price(symbol=SYMBOL)
            self.assertEqual(len(self.calls), 1)

    async def test_invalid_rows_and_types_fail_at_the_boundary(self) -> None:
        row = [SENT, "1", "2", "1", "1", "0", SENT + 59_999, "0", 0, "0", "0", "0"]
        for malformed in (row[:-1], [*row, "0"], [True, *row[1:]], [SENT, "bad", *row[2:]]):
            self.replies.append(httpx.Response(200, json=[malformed]))
            with self.assertRaises(ValueError):
                await self.market.fetch_klines(
                    query=KlinesQuery(symbol=SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1)
                )
        self.replies.append(httpx.Response(200, json=[row]))
        bars = await self.market.fetch_klines(
            query=KlinesQuery(symbol=SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1)
        )
        self.assertEqual(bars[0].close, Decimal(1))

    async def test_trailing_orders_preserve_wire_names_and_small_decimal_values(self) -> None:
        self.replies.append(
            order_reply(
                status="NEW",
                executedQty="0",
                avgPrice="0",
                side="SELL",
                time=None,
                origQty="0.00000001",
                type="TRAILING_STOP_MARKET",
                price="0",
                timeInForce="GTC",
                priceRate="0.1",
                workingType="MARK_PRICE",
            )
        )
        await self.orders.place_order(
            body=TrailingStopOrderBody(
                symbol=SYMBOL,
                client_order_id=ORDER.client_order_id,
                side=OrderSide.SELL,
                position_side=PositionSide.LONG,
                quantity=Decimal("1E-8"),
                callback_rate_percent=Decimal("0.1"),
                working_type=WorkingType.MARK_PRICE,
            )
        )
        submitted = self.queries[0]
        self.assertEqual(submitted["quantity"], ["0.00000001"])
        self.assertEqual(submitted["timeInForce"], ["GTC"])
        self.assertEqual(submitted["type"], ["TRAILING_STOP_MARKET"])
        self.assertEqual(submitted["callbackRate"], ["0.1"])
        self.assertNotIn("activationPrice", submitted)
        self.assertNotIn("price", submitted)
        self.assertEqual(submitted["workingType"], ["MARK_PRICE"])

    async def test_bad_history_range_or_invalid_limit_never_reaches_http(self) -> None:
        with self.assertRaises(ValueError):
            await self.market.fetch_aggregate_trades(
                query=AggregateTradesQuery(symbol=SYMBOL, start_time_milliseconds=5, end_time_milliseconds=1, limit=1)
            )
        with self.assertRaises(ValueError):
            await self.market.fetch_funding_rates(
                query=FundingRatesQuery(symbol=SYMBOL, start_time_milliseconds=-1, limit=20)
            )
        with self.assertRaises(ValueError):
            await self.market.fetch_order_book_depth(query=OrderBookDepthQuery(symbol=SYMBOL, limit=0))
        with self.assertRaises(ValueError):
            await self.market.fetch_klines(
                query=KlinesQuery(symbol=SYMBOL, interval=KlineInterval.HOUR, end_time_milliseconds=-1, limit=20)
            )
        self.assertFalse(self.calls)

    async def test_invalid_symbols_and_timeouts_fail_before_io(self) -> None:
        for symbol in ("", " ABC? ", "one two", "ETHUSDT/STREAM", "---"):
            with self.assertRaises(ValueError):
                await self.market.fetch_mark_price(symbol=symbol)
            with self.assertRaises(ValueError):
                StreamsAPI().stream_minute_klines(symbols=[symbol])
        self.assertEqual(self.market.httpx_client.base_url, httpx.URL("https://fapi.asterdex.com"))
        for stream_url in ("ws://", "wss://exchange.invalid:bad/stream?streams=", "https://exchange.invalid"):
            with self.assertRaises(ValueError):
                StreamSettings(stream_url=WebsocketUrl(stream_url))
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                open_httpx_client(timeout_seconds=timeout)
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
