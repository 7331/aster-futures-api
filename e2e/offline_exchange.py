import asyncio
from collections import deque
from decimal import Decimal
from secrets import token_hex
from typing import override
import unittest
from urllib.parse import parse_qs

from aster_futures_api.client import open_aster_api_httpx_client
from aster_futures_api.configuration import AsterAPIConfiguration, AsterCredentials, AsterStreamConfiguration
from aster_futures_api.enums import AsterKlineInterval, AsterOrderSide, AsterPositionSide
from aster_futures_api.market.models import (
    AsterAggregateTradesQuery,
    AsterDepthQuery,
    AsterFundingRatesQuery,
    AsterKlinesQuery,
)
from aster_futures_api.orders.enums import AsterTimeInForce, AsterWorkingType
from aster_futures_api.orders.models import (
    AsterCancelOrderBody,
    AsterLimitOrderBody,
    AsterOrderQuery,
    AsterTrailingStopOrderBody,
)
from aster_futures_api.service import AsterAPI
from aster_futures_api.streams.service import AsterStreamsAPI
import httpx
from pydantic import SecretStr

ADDRESS = "0x" + "0" * 40
SYMBOL = "TESTUSDT"
SENT = 1_700_000_000_000
ORDER = AsterLimitOrderBody(
    symbol=" testusdt ",
    side=AsterOrderSide.BUY,
    position_side=AsterPositionSide.LONG,
    price=Decimal(10),
    quantity=Decimal(1),
    time_in_force=AsterTimeInForce.IMMEDIATE_OR_CANCEL,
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
        self.credentials = AsterCredentials(user_address=ADDRESS, private_key=SecretStr(token_hex(32)))
        self.configuration = AsterAPIConfiguration(credentials=self.credentials, base_url="https://exchange.invalid")
        client = await self.enterAsyncContext(
            open_aster_api_httpx_client(configuration=self.configuration, transport=httpx.MockTransport(self.respond))
        )
        services = AsterAPI(httpx_client=client)
        self.orders = services.orders
        self.market = services.market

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

    async def test_order_and_cancellation_must_match(self) -> None:
        for reply in (order_reply(orderId=8), order_reply(symbol="OTHERUSDT")):
            self.replies.append(reply)
            with self.assertRaises(ValueError):
                await self.orders.fetch_order(query=AsterOrderQuery(symbol=SYMBOL, order_id=7))
        for reply in (httpx.Response(200, json={}), order_reply(), order_reply(status="CANCELED", orderId=9)):
            self.replies.append(reply)
            with self.assertRaises(ValueError):
                await self.orders.cancel_order(body=AsterCancelOrderBody(symbol=SYMBOL, order_id=7))
        self.replies.append(order_reply(status="CANCELED"))
        self.assertEqual(
            (await self.orders.cancel_order(body=AsterCancelOrderBody(symbol=SYMBOL, order_id=7))).order_id, 7
        )

    async def test_no_post_retry_and_no_signed_query_in_diagnostics(self) -> None:
        self.replies.extend([httpx.Response(400, json={"code": -5022, "msg": "offline-marker"}), order_reply()])
        with self.assertLogs("httpx", level="INFO") as logs:
            with self.assertRaises(httpx.HTTPStatusError) as rejected:
                await self.orders.place_order(body=ORDER)
            self.assertEqual(self.calls, ["POST /fapi/v3/order"])
            await self.orders.fetch_order(query=AsterOrderQuery(symbol=SYMBOL, order_id=7))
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
            (ValueError, httpx.Response(200, json={"symbol": "ELSE", "time": SENT, "price": "1"})),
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
                    query=AsterKlinesQuery(
                        symbol=SYMBOL, interval=AsterKlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1
                    )
                )
        self.replies.append(httpx.Response(200, json=[row]))
        bars = await self.market.fetch_klines(
            query=AsterKlinesQuery(
                symbol=SYMBOL, interval=AsterKlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1
            )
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
            body=AsterTrailingStopOrderBody(
                symbol=SYMBOL,
                client_order_id=ORDER.client_order_id,
                side=AsterOrderSide.SELL,
                position_side=AsterPositionSide.LONG,
                quantity=Decimal("1E-8"),
                callback_rate_percent=Decimal("0.1"),
                working_type=AsterWorkingType.MARK_PRICE,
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
                query=AsterAggregateTradesQuery(
                    symbol=SYMBOL, start_time_milliseconds=5, end_time_milliseconds=1, limit=1
                )
            )
        with self.assertRaises(ValueError):
            await self.market.fetch_funding_rates(
                query=AsterFundingRatesQuery(symbol=SYMBOL, start_time_milliseconds=-1, limit=20)
            )
        with self.assertRaises(ValueError):
            await self.market.fetch_order_book_depth(query=AsterDepthQuery(symbol=SYMBOL, limit=0))
        with self.assertRaises(ValueError):
            await self.market.fetch_klines(
                query=AsterKlinesQuery(
                    symbol=SYMBOL, interval=AsterKlineInterval.HOUR, end_time_milliseconds=-1, limit=20
                )
            )
        self.assertFalse(self.calls)

    async def test_invalid_symbols_and_timeouts_fail_before_io(self) -> None:
        for symbol in ("", " ABC? ", "one two", "ETHUSDT/STREAM", "---"):
            with self.assertRaises(ValueError):
                await self.market.fetch_mark(symbol=symbol)
            with self.assertRaises(ValueError):
                AsterStreamsAPI().stream_minute_klines(symbols=[symbol])
        for base_url in ("relative", "https://exchange.invalid:bad", "https://exchange.invalid/path?query"):
            with self.assertRaises((ValueError, httpx.InvalidURL)):
                AsterAPIConfiguration(base_url=base_url)
        for stream_url in ("ws://", "wss://exchange.invalid:bad/stream?streams=", "https://exchange.invalid"):
            with self.assertRaises(ValueError):
                AsterStreamConfiguration(stream_url=stream_url)
        with self.assertRaises(ValueError):
            AsterAPIConfiguration(credentials=self.credentials, base_url="http://exchange.invalid")
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                AsterAPIConfiguration(timeout_seconds=timeout)
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
