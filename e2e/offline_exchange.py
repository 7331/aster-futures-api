import asyncio
from collections import deque
from decimal import Decimal
from importlib.metadata import distribution
from importlib.util import find_spec
from secrets import token_hex
from typing import override
import unittest
from urllib.parse import parse_qs

from aster_futures_api.account.enums import MarginType
from aster_futures_api.account.models import AsterCredentials, LeverageBody, MarginTypeBody
from aster_futures_api.enums import KlineInterval, OrderSide, PositionSide
from aster_futures_api.lifespan import open_aster
from aster_futures_api.market.models import (
    AggregateTradesQuery,
    DepthQuery,
    ExchangeInformation,
    FundingRatesQuery,
    KlinesQuery,
    LimitOrderSizing,
)
from aster_futures_api.orders.enums import TimeInForce, WorkingType
from aster_futures_api.orders.models import (
    CancelOrderBody,
    ClientOrderQuery,
    LimitOrderRequest,
    OrderQuery,
    TrailingStopOrderRequest,
)
from aster_futures_api.service import AsterAPI
import httpx
from pydantic import SecretStr

ADDRESS = "0x" + "0" * 40
SYMBOL = "TESTUSDT"
SENT = 1_700_000_000_000
ORDER = LimitOrderRequest(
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


def position_row(**changes: object) -> dict[str, object]:
    return {
        "symbol": SYMBOL,
        "positionSide": "LONG",
        "positionAmt": "0",
        "entryPrice": "0",
        "markPrice": "10",
        "liquidationPrice": "0",
        "isolatedMargin": "0",
        "leverage": "2",
        "marginType": "isolated",
        "unRealizedProfit": "0",
        **changes,
    }


def missing_order() -> httpx.Response:
    return httpx.Response(400, json={"code": -2013, "msg": "Order does not exist"})


def listing_reply(*, step: str = "0.1") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "symbols": [
                {
                    "symbol": SYMBOL,
                    "status": "TRADING",
                    "contractType": "PERPETUAL",
                    "baseAsset": "TEST",
                    "quoteAsset": "USDT",
                    "onboardDate": SENT,
                    "symbolType": 0,
                    "underlyingSubType": [],
                    "tags": ["example"],
                    "channel": "",
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.05", "minPrice": "0.05", "maxPrice": "50"},
                        {"filterType": "LOT_SIZE", "stepSize": step, "minQty": "1", "maxQty": "100"},
                        {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.2", "minQty": "0.2", "maxQty": "30"},
                        {"filterType": "MIN_NOTIONAL", "notional": "5"},
                        {"filterType": "PERCENT_PRICE", "multiplierUp": "1.05", "multiplierDown": "0.95"},
                        {"filterType": "NEW_LIMIT", "unrecognized": True},
                    ],
                }
            ]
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
        self.services = await self.enterAsyncContext(
            open_aster(
                credentials=self.credentials,
                base_url="https://exchange.invalid",
                http_transport=httpx.MockTransport(self.respond),
            )
        )
        self.orders = self.services.orders
        self.market = self.services.market
        self.account = self.services.account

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

    def test_library_has_no_command_entry_point(self) -> None:
        package = distribution("aster-futures-api")
        self.assertFalse(package.entry_points.select(group="console_scripts"))
        self.assertIsNone(find_spec("aster_futures_api.cli"))
        self.assertIsNone(find_spec("aster_futures_api.__main__"))

    async def test_injected_public_client_is_borrowed(self) -> None:
        self.replies.append(httpx.Response(200, json={"symbol": SYMBOL, "price": "42", "time": SENT}))
        async with httpx.AsyncClient(
            base_url="https://exchange.invalid", transport=httpx.MockTransport(self.respond)
        ) as client:
            api = AsterAPI(httpx_client=client)
            self.assertIs(api.market.httpx_client, client)
            self.assertEqual((await api.market.fetch_price(symbol=" testusdt ")).price, Decimal(42))
            with self.assertRaises(ValueError):
                await api.account.fetch_balances()
            with self.assertRaises(ValueError):
                await api.orders.place_order(body=ORDER)
            await api.streams.aclose()
            self.assertFalse(client.is_closed)
        self.assertTrue(client.is_closed)
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"])
        self.assertEqual(self.queries, [{"symbol": [SYMBOL]}])

    async def test_owned_client_lifetime_and_credentials_are_shared(self) -> None:
        async with open_aster(credentials=self.credentials, http_transport=httpx.MockTransport(self.respond)) as api:
            client = api.market.httpx_client
            self.assertIs(type(client), httpx.AsyncClient)
            self.assertIs(api.orders.httpx_client, client)
            self.assertIs(api.account.httpx_client, client)
            self.assertFalse(client.is_closed)
        self.assertTrue(client.is_closed)
        self.assertTrue(api.streams.closed.is_set())
        self.assertNotIn(
            self.credentials.private_key.get_secret_value(), repr(self.credentials) + self.credentials.model_dump_json()
        )
        with self.assertRaises(ValueError):
            AsterCredentials(user_address="invalid", private_key=self.credentials.private_key)
        with self.assertRaises(ValueError):
            async with open_aster(
                credentials=AsterCredentials(
                    user_address=ADDRESS, agent_address=ADDRESS, private_key=self.credentials.private_key
                )
            ):
                self.fail("A mismatched agent address opened a signed session")

    async def test_signing_is_confined_to_authenticated_requests(self) -> None:
        self.replies.extend(
            [
                httpx.Response(200, json=[]),
                httpx.Response(200, json=[]),
                httpx.Response(200, json={"symbol": SYMBOL, "price": "42", "time": SENT}),
            ]
        )
        await self.account.fetch_balances()
        await self.account.fetch_balances()
        await self.market.fetch_price(symbol=SYMBOL)
        first, second, public = self.queries
        self.assertEqual(public, {"symbol": [SYMBOL]})
        self.assertGreater(int(second["nonce"][0]), int(first["nonce"][0]))
        self.assertEqual(first["signer"], second["signer"])
        self.assertEqual(first["user"], [ADDRESS])
        self.assertTrue(first["signature"][0].startswith("0x"))

    async def test_only_the_expected_host_and_api_path_can_receive_signed_requests(self) -> None:
        for destination in (
            "https://other.invalid/fapi/v3/order",
            "https://exchange.invalid:8000/fapi/v3/balance",
            "http://exchange.invalid/fapi/v3/balance",
            "https://exchange.invalid/somewhere",
        ):
            with self.assertRaises(ValueError):
                self.account.authentication(httpx.Request("GET", destination))
        self.assertFalse(self.calls)

    async def test_public_rate_limits_preserve_retry_headers_without_retry(self) -> None:
        for status in (418, 429):
            response = httpx.Response(status, headers={"Retry-After": "60"})
            self.replies.append(response)
            with self.assertRaises(httpx.HTTPStatusError) as failure:
                await self.market.fetch_price(symbol=SYMBOL)
            self.assertIs(failure.exception.response, response)
            self.assertEqual(failure.exception.response.headers["Retry-After"], "60")
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"] * 2)

    async def test_http_status_errors_preserve_the_original_response(self) -> None:
        for response in (
            httpx.Response(400, json={"code": -2013}),
            httpx.Response(403),
            httpx.Response(418, headers={"Retry-After": "120"}),
            httpx.Response(429, json={"code": -1015}),
            httpx.Response(503),
        ):
            self.replies.append(response)
            with self.assertRaises(httpx.HTTPStatusError) as failure:
                await self.orders.place_order(body=ORDER)
            self.assertIs(failure.exception.response, response)
            self.assertEqual(failure.exception.request.method, "POST")
        self.assertEqual(self.calls, ["POST /fapi/v3/order"] * 5)

    async def test_signed_call_does_not_follow_redirects_or_retry(self) -> None:
        self.replies.append(httpx.Response(307, headers={"Location": "https://other.invalid"}))
        with self.assertRaises(httpx.HTTPStatusError):
            await self.orders.place_order(body=ORDER)
        self.replies.append(httpx.Response(504))
        with self.assertRaises(httpx.HTTPStatusError):
            await self.account.fetch_balances()
        self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/balance"])

    async def test_signed_connection_failures_are_unchanged(self) -> None:
        for error in (httpx.ConnectError("unavailable"), httpx.ReadTimeout("unconfirmed")):
            self.next_failure = error
            with self.assertRaises(httpx.HTTPError) as failure:
                await self.orders.place_order(body=ORDER)
            self.assertIs(failure.exception, error)
        self.assertEqual(self.calls, ["POST /fapi/v3/order"] * 2)

    async def test_trailing_stop_matches_its_original_type_after_triggering(self) -> None:
        request = TrailingStopOrderRequest(
            symbol=SYMBOL,
            client_order_id=ORDER.client_order_id,
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            quantity=Decimal(1),
            activation_price=Decimal("9.8"),
            callback_rate_percent=Decimal("0.3"),
            working_type=WorkingType.MARK_PRICE,
        )
        terms = {
            "type": "MARKET",
            "origType": "TRAILING_STOP_MARKET",
            "side": "SELL",
            "timeInForce": "GTC",
            "priceRate": "0.3",
            "activatePrice": "9.8",
            "workingType": "MARK_PRICE",
        }
        for mismatched in (
            {"activatePrice": "9"},
            {"priceRate": "0.4"},
            {"workingType": "CONTRACT_PRICE"},
            {"origType": "LIMIT"},
            {"type": "LIMIT"},
            {"timeInForce": "IOC"},
        ):
            self.replies.append(order_reply(**(terms | mismatched)))
            found = await self.orders.fetch_order(query=OrderQuery(symbol=SYMBOL, order_id=7))
            with self.assertRaises(ValueError):
                found.require_lookup(order=request, sent_at_milliseconds=SENT)
        self.replies.append(order_reply(**terms))
        filled = await self.orders.fetch_order(query=OrderQuery(symbol=SYMBOL, order_id=7))
        filled.require_lookup(order=request, sent_at_milliseconds=SENT)
        self.assertTrue(filled.is_settled)

    async def test_uncertain_submission_is_sent_exactly_once(self) -> None:
        for response in (
            httpx.Response(200, json={"code": -1007}),
            httpx.Response(200, json={}),
            order_reply(time=None, side="SELL"),
            order_reply(time=None, positionSide="SHORT"),
            order_reply(time=None, clientOrderId="another"),
            order_reply(time=None, origQty="2"),
            order_reply(time=None, executedQty="0.5"),
            order_reply(time=SENT - 1),
            order_reply(time=2 * SENT),
            order_reply(time=None, type="MARKET"),
            order_reply(time=None, origType="MARKET"),
            order_reply(time=None, price="11"),
            order_reply(time=None, timeInForce="GTC"),
            order_reply(time=None, avgPrice="NaN"),
        ):
            with self.subTest(response=type(response).__name__):
                self.calls.clear()
                self.replies.append(response)
                with self.assertRaises(ValueError):
                    await self.orders.place_order(body=ORDER)
                self.assertEqual(self.calls, ["POST /fapi/v3/order"])

    async def test_signing_time_is_available_before_network_io(self) -> None:
        captured: list[int] = []

        def persist(sent_at_milliseconds: int) -> None:
            self.assertFalse(self.calls)
            captured.append(sent_at_milliseconds)
            self.replies.append(order_reply(time=sent_at_milliseconds))

        placed = await self.orders.place_order(body=ORDER, on_signed=persist)
        self.assertEqual(captured, [int(self.queries[0]["nonce"][0]) // 1_000])
        self.assertEqual(self.calls, ["POST /fapi/v3/order"])
        self.assertTrue(placed.is_settled)

    async def test_failed_persistence_never_submits(self) -> None:
        def fail(sent_at_milliseconds: int) -> None:
            raise OSError(sent_at_milliseconds)

        with self.assertRaises(OSError):
            await self.orders.place_order(body=ORDER, on_signed=fail)
        self.assertFalse(self.calls)

    async def test_lookup_requires_evidence_matching_the_original_order(self) -> None:
        for changes in (
            {"time": None},
            {"time": SENT - 1},
            {"time": SENT + 10_001},
            {"side": "SELL"},
            {"positionSide": "SHORT"},
            {"origQty": "2", "executedQty": "2"},
            {"timeInForce": "GTC"},
            {"price": "12"},
            {"type": "MARKET"},
            {"origType": "MARKET"},
            {"side": None},
        ):
            self.replies.append(order_reply(**changes))
            result = await self.orders.fetch_order_by_client_id(
                query=ClientOrderQuery(symbol=SYMBOL, client_order_id=ORDER.client_order_id)
            )
            with self.assertRaises(ValueError):
                result.require_lookup(order=ORDER, sent_at_milliseconds=SENT)
        self.replies.append(order_reply(status="EXPIRED", executedQty="0.5"))
        partial = await self.orders.fetch_order(query=OrderQuery(symbol=SYMBOL, order_id=7))
        partial.require_lookup(order=ORDER, sent_at_milliseconds=SENT)
        self.assertTrue(partial.is_settled)
        self.assertFalse(partial.is_filled)

    async def test_order_lookup_surfaces_all_http_failures(self) -> None:
        query = ClientOrderQuery(symbol=SYMBOL, client_order_id=ORDER.client_order_id)
        for response in (missing_order(), httpx.Response(403, json={"code": -2013}), httpx.Response(503)):
            self.replies.append(response)
            with self.assertRaises(httpx.HTTPStatusError) as failure:
                await self.orders.fetch_order_by_client_id(query=query)
            self.assertIs(failure.exception.response, response)
            self.assertEqual(self.queries[-1]["origClientOrderId"], [ORDER.client_order_id])
        self.assertEqual(len(self.calls), 3)

    async def test_final_order_does_not_count_as_open(self) -> None:
        for status in ("FILLED", "CANCELED", "EXPIRED", "REJECTED", "NEW"):
            self.replies.append(
                httpx.Response(
                    200,
                    json=[
                        {
                            "orderId": 7,
                            "clientOrderId": "order",
                            "symbol": SYMBOL,
                            "status": status,
                            "side": "BUY",
                            "positionSide": "LONG",
                            "type": "LIMIT",
                            "price": "10",
                            "origQty": "1",
                            "stopPrice": "0",
                            "closePosition": False,
                        }
                    ],
                )
            )
            if status == "NEW":
                self.assertEqual(len(await self.orders.fetch_open_orders(symbol=SYMBOL)), 1)
            else:
                with self.assertRaises(ValueError):
                    await self.orders.fetch_open_orders(symbol=SYMBOL)

    async def test_order_and_cancellation_must_match(self) -> None:
        for reply in (order_reply(orderId=8), order_reply(symbol="OTHERUSDT")):
            self.replies.append(reply)
            with self.assertRaises(ValueError):
                await self.orders.fetch_order(query=OrderQuery(symbol=SYMBOL, order_id=7))
        for reply in (httpx.Response(200, json={}), order_reply(), order_reply(status="CANCELED", orderId=9)):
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

    async def test_signed_read_errors_keep_credentials_out_of_the_request_url(self) -> None:
        self.replies.append(httpx.Response(400, json={"code": -2013}))
        with self.assertLogs("httpx", level="INFO") as logs, self.assertRaises(httpx.HTTPStatusError) as failure:
            await self.orders.fetch_order_by_client_id(
                query=ClientOrderQuery(symbol=SYMBOL, client_order_id="test/a:b")
            )
        error = failure.exception
        diagnostics = repr(error) + str(error) + str(error.request.url) + str(logs.output)
        wire = self.queries[0]
        self.assertEqual(wire["origClientOrderId"], ["test/a:b"])
        for name in ("user", "signer", "nonce", "signature"):
            self.assertNotIn(wire[name][0], diagnostics)
        self.assertNotIn(self.credentials.private_key.get_secret_value(), diagnostics)

    async def test_invalid_signed_lists_keep_response_values_out_of_diagnostics(self) -> None:
        for fetch in (self.account.fetch_balances, self.orders.fetch_open_orders):
            for data in (["private-marker"], [{"asset": "private-marker"}], {"value": "private-marker"}):
                self.replies.append(httpx.Response(200, json=data))
                with self.assertRaises(ValueError) as failure:
                    await fetch()
                self.assertNotIn("private-marker", str(failure.exception))
                self.assertNotIn("private-marker", repr(failure.exception))

    async def test_account_operations_validate_one_exchange_reply_each(self) -> None:
        self.replies.extend(
            [
                httpx.Response(400, json={"code": -4046}),
                httpx.Response(200, json={"code": 200}),
                httpx.Response(200, json={"code": "200"}),
                httpx.Response(200, json={}),
                httpx.Response(200, json={"leverage": 3, "symbol": SYMBOL}),
                httpx.Response(200, json={"leverage": 2, "symbol": "OTHERUSDT"}),
                httpx.Response(200, json={"leverage": 2, "symbol": SYMBOL}),
            ]
        )
        with self.assertRaises(httpx.HTTPStatusError) as unchanged:
            await self.account.set_margin_type(body=MarginTypeBody(symbol=SYMBOL, margin_type=MarginType.ISOLATED))
        self.assertEqual(unchanged.exception.response.status_code, 400)
        for _ in range(2):
            await self.account.set_margin_type(body=MarginTypeBody(symbol=SYMBOL, margin_type=MarginType.ISOLATED))
        with self.assertRaises(ValueError):
            await self.account.set_margin_type(body=MarginTypeBody(symbol=SYMBOL, margin_type=MarginType.ISOLATED))
        for _ in range(2):
            with self.assertRaises(ValueError):
                await self.account.set_leverage(body=LeverageBody(symbol=SYMBOL, leverage=2))
        change = await self.account.set_leverage(body=LeverageBody(symbol=SYMBOL, leverage=2))
        self.assertEqual(change.leverage, 2)
        self.assertEqual(self.calls, ["POST /fapi/v3/marginType"] * 4 + ["POST /fapi/v3/leverage"] * 3)

    async def test_requested_position_cannot_disappear_or_change_symbol(self) -> None:
        for rows in ([], [position_row(symbol="OTHERUSDT")]):
            self.replies.append(httpx.Response(200, json=rows))
            with self.assertRaises(ValueError):
                await self.account.fetch_positions(symbol=SYMBOL)
        self.replies.append(httpx.Response(200, json=[position_row()]))
        self.assertEqual((await self.account.fetch_positions(symbol=SYMBOL))[0].direction, 0)

    async def test_transient_public_reads_retry_with_a_bound(self) -> None:
        self.next_failure = httpx.ConnectError("unavailable")
        self.replies.extend([httpx.Response(502), httpx.Response(503)])
        with self.assertRaises(httpx.HTTPStatusError):
            await self.market.fetch_price(symbol=SYMBOL)
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"] * 3)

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

    async def test_funding_clocks_require_integer_milliseconds(self) -> None:
        mark = {"symbol": SYMBOL, "time": SENT, "markPrice": "1", "indexPrice": "1"}
        for invalid in (True, "1", -1):
            self.replies.append(httpx.Response(200, json={**mark, "nextFundingTime": invalid}))
            with self.assertRaises(ValueError):
                await self.market.fetch_mark(symbol=SYMBOL)
        self.replies.append(httpx.Response(200, json={**mark, "nextFundingTime": 0}))
        self.assertEqual((await self.market.fetch_mark(symbol=SYMBOL)).next_funding_time_milliseconds, 0)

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

    async def test_listing_round_trip_and_fresh_reads(self) -> None:
        self.replies.extend([listing_reply(), listing_reply(step="0.2"), listing_reply(step="0")])
        directory = await self.market.fetch_exchange_information()
        self.assertEqual(directory, ExchangeInformation.model_validate_json(directory.model_dump_json()))
        listing = directory.get_symbol(symbol=" testusdt ")
        self.assertEqual(listing.tags, ("example",))
        self.assertEqual(listing.rules.get_buy_price_cap(Decimal(70)), Decimal(50))
        self.assertEqual(listing.rules.floor_quantity(Decimal("0.39")), Decimal("0.3"))
        self.assertEqual(listing.rules.floor_market_quantity(Decimal("0.39")), Decimal("0.2"))
        with self.assertRaises(ValueError):
            directory.get_symbol(symbol="MISSING")
        changed = await self.market.fetch_exchange_information()
        self.assertEqual(changed.get_symbol(symbol=SYMBOL).rules.quantity_step_size, Decimal("0.2"))
        with self.assertRaises(ValueError):
            await self.market.fetch_exchange_information()
        self.assertEqual(len(self.calls), 3)

    async def test_fee_mismatch_and_error_propagate(self) -> None:
        self.replies.extend(
            [
                httpx.Response(
                    200, json={"symbol": "OTHER", "makerCommissionRate": "0", "takerCommissionRate": "0.001"}
                ),
                httpx.Response(403),
            ]
        )
        with self.assertRaises(ValueError):
            await self.account.fetch_commission_rate(symbol=SYMBOL)
        with self.assertRaises(httpx.HTTPStatusError):
            await self.account.fetch_commission_rate(symbol=SYMBOL)

    def test_rounding_cannot_raise_a_budget_to_the_minimum(self) -> None:
        rules = LimitOrderSizing(
            price_tick_size=Decimal("0.1"),
            quantity_step_size=Decimal(1),
            minimum_quantity=Decimal(10),
            minimum_notional=Decimal(5),
            buy_price_multiplier_up=Decimal("1.2"),
        )
        self.assertEqual(rules.get_minimum_limit_quantity(price=Decimal(1)), Decimal(10))
        self.assertEqual(rules.get_minimum_limit_quantity(price=Decimal("0.3")), Decimal(17))
        self.assertEqual(rules.floor_quantity_for_notional(Decimal(5), price=Decimal(1)), Decimal(5))
        self.assertEqual(rules.floor_quantity_for_notional(Decimal("0.9"), price=Decimal(1)), Decimal(0))
        for value in (Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("Infinity")):
            with self.assertRaises(ValueError):
                rules.floor_quantity_for_notional(value, price=Decimal(1))
            with self.assertRaises(ValueError):
                rules.get_minimum_limit_quantity(price=value)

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
            body=TrailingStopOrderRequest(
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
            await self.market.fetch_order_book_depth(query=DepthQuery(symbol=SYMBOL, limit=0))
        with self.assertRaises(ValueError):
            await self.market.fetch_klines(
                query=KlinesQuery(symbol=SYMBOL, interval=KlineInterval.HOUR, end_time_milliseconds=-1, limit=20)
            )
        self.assertFalse(self.calls)

    async def test_invalid_symbols_and_timeouts_fail_before_io(self) -> None:
        for symbol in ("", " ABC? ", "one two", "ETHUSDT/STREAM", "---"):
            with self.assertRaises(ValueError):
                await self.market.fetch_mark(symbol=symbol)
            with self.assertRaises(ValueError):
                self.services.streams.stream_minute_klines(symbols=[symbol])
        for base_url in ("relative", "https://exchange.invalid:bad", "https://exchange.invalid/path?query"):
            with self.assertRaises((ValueError, httpx.InvalidURL)):
                async with open_aster(base_url=base_url):
                    self.fail("An invalid URL opened a client")
        for stream_url in ("ws://", "wss://exchange.invalid:bad/stream?streams=", "https://exchange.invalid"):
            with self.assertRaises(ValueError):
                async with open_aster(stream_url=stream_url):
                    self.fail("An invalid stream URL opened a client")
        with self.assertRaises(ValueError):
            async with open_aster(
                credentials=self.credentials,
                base_url="http://exchange.invalid",
            ):
                self.fail("A signed session accepted plain HTTP")
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                async with open_aster(timeout_seconds=timeout):
                    self.fail("An invalid timeout opened a client")
        self.assertFalse(self.calls)

    async def test_invalid_combination_of_trade_ranges_never_reaches_http(self) -> None:
        for start, end in ((None, None), (1, None), (None, 2)):
            with self.assertRaises(ValueError):
                AggregateTradesQuery(symbol=SYMBOL, limit=1, start_time_milliseconds=start, end_time_milliseconds=end)
        with self.assertRaises(ValueError):
            AggregateTradesQuery(
                symbol=SYMBOL, aggregate_id=0, limit=1, start_time_milliseconds=0, end_time_milliseconds=1
            )
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
