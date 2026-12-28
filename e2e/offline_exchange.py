import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import suppress
from decimal import Decimal
from functools import partial
from secrets import token_hex
from typing import override
import unittest
from urllib.parse import parse_qs

from aster_futures_api.account.enums import MarginType
from aster_futures_api.account.models import LeverageBody, MarginTypeBody, UserTradesQuery
from aster_futures_api.account.service import AccountAPI
from aster_futures_api.client import Signer, open_httpx_client
from aster_futures_api.enums import KlineInterval, OrderSide, PositionSide
from aster_futures_api.market.models import (
    AggregateTradesQuery,
    FundingRatesQuery,
    KlinesQuery,
    MarkPriceKlinesQuery,
    OrderBookDepthQuery,
)
from aster_futures_api.market.service import MarketAPI
from aster_futures_api.orders.enums import TimeInForce, WorkingType
from aster_futures_api.orders.models import (
    LimitOrderBody,
    OrderQuery,
    StopMarketOrderBody,
    TrailingStopOrderBody,
)
from aster_futures_api.orders.service import OrdersAPI
import httpx
from pydantic import SecretStr
from structlog.testing import capture_logs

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
        self.account = AccountAPI(httpx_client=signed_client)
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
                await self.orders.cancel_order(body=OrderQuery(symbol=SYMBOL, order_id=7))
        self.replies.append(order_reply(status="CANCELED"))
        self.assertEqual((await self.orders.cancel_order(body=OrderQuery(symbol=SYMBOL, order_id=7))).order_id, 7)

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

    async def test_signed_parameters_stay_out_of_http_errors_and_redirects(self) -> None:
        order = OrderQuery(symbol=SYMBOL, order_id=7)
        requests = (
            partial(self.orders.fetch_order, query=order),
            partial(self.orders.place_order, body=ORDER),
            partial(self.orders.cancel_order, body=order),
        )
        for submit in requests:
            self.replies.append(httpx.Response(307, headers={"Location": "/offline-redirect"}))
            with self.assertRaises(httpx.HTTPStatusError) as rejected:
                await submit()
            response = rejected.exception.response
            self.assertIsNotNone(response.next_request)
            self.next_failure = httpx.ReadTimeout("offline")
            with self.assertRaises(httpx.ReadTimeout) as timeout:
                await submit()
            for request in (
                rejected.exception.request,
                response.request,
                response.next_request,
                timeout.exception.request,
            ):
                if request is None:
                    self.fail("A redirect must include the next request")
                self.assertNotIn("target", request.extensions)
                self.assertNotIn("signature=", str(request.url))
                self.assertNotIn(b"signature=", await request.aread())
        self.assertEqual(len(self.queries), 6)
        for fields in self.queries:
            self.assertTrue(fields["signature"][0].startswith("0x"))

    async def test_every_method_logs_the_whole_reply_also_when_aster_rejects_it(self) -> None:
        trades = AggregateTradesQuery(
            symbol=SYMBOL, start_time_milliseconds=SENT, end_time_milliseconds=SENT + 1, limit=1
        )
        klines = KlinesQuery(symbol=SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1)
        mark_klines = MarkPriceKlinesQuery(
            symbol=SYMBOL, interval=KlineInterval.MINUTE, start_time_milliseconds=SENT, limit=1
        )
        funding = FundingRatesQuery(symbol=SYMBOL, start_time_milliseconds=SENT, limit=1)
        margin_type = MarginTypeBody(symbol=SYMBOL, margin_type=MarginType.ISOLATED)
        methods: list[Callable[[], Awaitable[object]]] = [
            self.orders.fetch_open_orders,
            partial(self.orders.fetch_order, query=OrderQuery(symbol=SYMBOL, order_id=7)),
            partial(self.orders.cancel_order, body=OrderQuery(symbol=SYMBOL, order_id=7)),
            partial(self.orders.place_order, body=ORDER),
            self.account.fetch_balances,
            self.account.fetch_all_positions,
            partial(self.account.fetch_positions, symbol=SYMBOL),
            partial(self.account.fetch_commission_rate, symbol=SYMBOL),
            self.account.fetch_leverage_brackets,
            partial(self.account.fetch_user_trades, query=UserTradesQuery(symbol=SYMBOL, limit=1)),
            partial(self.account.set_margin_type, body=margin_type),
            partial(self.account.set_leverage, body=LeverageBody(symbol=SYMBOL, leverage=2)),
            self.market.fetch_server_time,
            self.market.fetch_exchange_information,
            partial(self.market.fetch_price, symbol=SYMBOL),
            partial(self.market.fetch_mark_price, symbol=SYMBOL),
            partial(self.market.fetch_book_ticker, symbol=SYMBOL),
            partial(self.market.fetch_remaining_openable_notional, symbol=SYMBOL, leverage=2),
            partial(self.market.fetch_order_book_depth, query=OrderBookDepthQuery(symbol=SYMBOL, limit=5)),
            partial(self.market.fetch_aggregate_trades, query=trades),
            partial(self.market.fetch_funding_rates, query=funding),
            partial(self.market.fetch_klines, query=klines),
            partial(self.market.fetch_mark_price_klines, query=mark_klines),
        ]
        names: set[str] = set()
        for method in methods:
            for status_code in (200, 400):
                reply = httpx.Response(
                    status_code, json={"code": -5018, "msg": "maximum notional value limit " * 2_000}
                )
                self.replies.append(reply)
                with (
                    capture_logs() as entries,
                    suppress(httpx.HTTPStatusError, ValueError, KeyError, AttributeError, TypeError),
                ):
                    await method()
                [entry] = entries
                names.add(entry["event"])
                with self.subTest(method=entry["event"], status_code=status_code):
                    self.assertEqual(entry["response"], reply.text)
                    self.assertNotIn("signature", repr(entry))
        services = (OrdersAPI, AccountAPI, MarketAPI)
        self.assertEqual(names, {name for service in services for name in vars(service) if not name.startswith("_")})

    async def test_remaining_openable_notional_reads_a_full_and_an_unlimited_contract(self) -> None:
        for value in ("0", "4881548.82560000", "-1"):
            self.replies.append(httpx.Response(200, json={"remainingOpenableNotionalValue": value}))
            room = await self.market.fetch_remaining_openable_notional(symbol=SYMBOL, leverage=2)
            self.assertEqual(room, Decimal(value))

    async def test_a_logged_order_shows_its_terms(self) -> None:
        self.replies.append(order_reply())
        with capture_logs() as entries:
            await self.orders.place_order(body=ORDER)
        self.assertEqual((entries[0]["body"]["symbol"], entries[0]["body"]["quantity"]), (ORDER.symbol, "1"))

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
        ):
            self.calls.clear()
            self.replies.append(reply)
            with self.assertRaises(error):
                await self.market.fetch_price(symbol=SYMBOL)
            self.assertEqual(len(self.calls), 1)

    async def test_invalid_rows_and_types_fail_at_the_boundary(self) -> None:
        row = [SENT, "1", "2", "1", "1", "0", SENT + 59_999, "0", 0, "0", "0", "0"]
        self.replies.append(httpx.Response(200, json=[[SENT, "bad", *row[2:]]]))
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

    async def test_stop_market_orders_preserve_wire_names_and_stop_price(self) -> None:
        self.replies.append(
            order_reply(
                status="NEW",
                executedQty="0",
                avgPrice="0",
                side="SELL",
                time=None,
                origQty="0.2",
                type="STOP_MARKET",
                price="0",
                stopPrice="100.79",
                timeInForce="GTC",
                workingType="CONTRACT_PRICE",
            )
        )
        placed = await self.orders.place_order(
            body=StopMarketOrderBody(
                symbol=SYMBOL,
                client_order_id=ORDER.client_order_id,
                side=OrderSide.SELL,
                position_side=PositionSide.LONG,
                quantity=Decimal("0.2"),
                stop_price=Decimal("100.79"),
                working_type=WorkingType.CONTRACT_PRICE,
            )
        )
        submitted = self.queries[0]
        self.assertEqual(submitted["quantity"], ["0.2"])
        self.assertEqual(submitted["timeInForce"], ["GTC"])
        self.assertEqual(submitted["type"], ["STOP_MARKET"])
        self.assertEqual(submitted["stopPrice"], ["100.79"])
        self.assertNotIn("price", submitted)
        self.assertEqual(submitted["workingType"], ["CONTRACT_PRICE"])
        self.assertEqual(placed.stop_price, Decimal("100.79"))

    async def test_invalid_timeouts_fail_before_io(self) -> None:
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                open_httpx_client(timeout_seconds=timeout)
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
