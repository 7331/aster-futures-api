import asyncio
from collections import deque
from collections.abc import Mapping
from decimal import Decimal
from importlib.metadata import distribution
from importlib.util import find_spec
from secrets import token_hex
from typing import override
import unittest
from urllib.parse import parse_qs, urlencode

from aster_futures_api.account.authentication import AsterRequestSigner
from aster_futures_api.account.enums import MarginType
from aster_futures_api.account.models import SignedRequest
from aster_futures_api.enums import KlineInterval, OrderSide, PositionSide, RateLimitKind
from aster_futures_api.lifespan import open_aster
from aster_futures_api.market.models import ExchangeInformation, LimitOrderSizing
from aster_futures_api.orders.enums import TimeInForce, WorkingType
from aster_futures_api.orders.models import LimitOrderRequest, TrailingStopOrderRequest
from aster_futures_api.orders.service import AsterOrderOutcomeUnknownError
from aster_futures_api.responses import AsterApiError, AsterRateLimitedError, AsterUnavailableError, RateLimits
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


class OfflineSigner:
    def sign_request(self, parameters: Mapping[str, str], *, user_address: str) -> SignedRequest:
        query = urlencode({**parameters, "user": user_address, "nonce": SENT * 1_000, "signature": "offline-marker"})
        return SignedRequest(query=SecretStr(query), nonce_microseconds=SENT * 1_000)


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
        self.replies: deque[httpx.Response | BaseException] = deque()
        self.calls: list[str] = []
        self.queries: list[dict[str, list[str]]] = []
        self.services = await self.enterAsyncContext(
            open_aster(
                signer=OfflineSigner(),
                user_address=ADDRESS,
                base_url="https://exchange.invalid",
                http_transport=httpx.MockTransport(self.respond),
            )
        )
        self.orders = self.services.orders
        self.market = self.services.market
        self.account = self.services.account

    async def respond(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        self.queries.append(parse_qs((request.url.query or request.content).decode()))
        await asyncio.sleep(0)
        reply = self.replies.popleft()
        if isinstance(reply, BaseException):
            raise reply
        return reply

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
                await api.orders.place_order(order=ORDER)
            await api.streams.close()
            self.assertFalse(client.is_closed)
        self.assertTrue(client.is_closed)
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"])
        self.assertEqual(self.queries, [{"symbol": [SYMBOL]}])

    async def test_owned_client_lifetime_and_credentials_are_shared(self) -> None:
        async with open_aster(
            signer=OfflineSigner(), user_address=ADDRESS, http_transport=httpx.MockTransport(self.respond)
        ) as api:
            client = api.market.httpx_client
            self.assertIs(api.orders.httpx_client, client)
            self.assertIs(api.account.httpx_client, client)
            self.assertFalse(client.is_closed)
        self.assertTrue(client.is_closed)
        self.assertTrue(api.streams.closed.is_set())
        with self.assertRaises(ValueError):
            async with open_aster(signer=OfflineSigner()):
                self.fail("Incomplete signing credentials created a session")
        with self.assertRaises(ValueError):
            async with open_aster(signer=OfflineSigner(), user_address="invalid"):
                self.fail("An invalid user address created a session")

    def test_optional_signer_masks_credentials_and_advances_nonce(self) -> None:
        key = SecretStr(token_hex(32))
        signer = AsterRequestSigner(private_key=key)
        first = signer.sign_request({"symbol": SYMBOL}, user_address=ADDRESS)
        second = signer.sign_request({"symbol": SYMBOL}, user_address=ADDRESS)
        self.assertGreater(second.nonce_microseconds, first.nonce_microseconds)
        fields = parse_qs(first.query.get_secret_value())
        self.assertEqual(fields["signer"], [signer.address])
        self.assertEqual(fields["nonce"], [str(first.nonce_microseconds)])
        self.assertEqual(fields["user"], [ADDRESS])
        self.assertEqual(fields["symbol"], [SYMBOL])
        self.assertTrue(fields["signature"][0].startswith("0x"))
        self.assertNotIn("signature", repr(first) + first.model_dump_json())
        self.assertNotIn(key.get_secret_value(), repr(signer))

    async def test_order_throttle_allows_market_data_and_reconciliation(self) -> None:
        for status in (200, 400, 429):
            self.calls.clear()
            self.replies.extend(
                [
                    httpx.Response(status, json={"code": -1015}, headers={"Retry-After": "60"}),
                    httpx.Response(200, json={"symbol": SYMBOL, "price": "42", "time": SENT}),
                    order_reply(),
                ]
            )
            async with open_aster(
                signer=OfflineSigner(), user_address=ADDRESS, http_transport=httpx.MockTransport(self.respond)
            ) as api:
                for _ in range(2):
                    with self.assertRaises(AsterRateLimitedError) as raised:
                        await api.orders.place_order(order=ORDER)
                    self.assertIs(raised.exception.kind, RateLimitKind.ORDERS)
                    self.assertGreater(raised.exception.retry_after_seconds, 59)
                await api.market.fetch_price(symbol=SYMBOL)
                await api.orders.fetch_order(symbol=SYMBOL, order_id=7)
            self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/ticker/price", "GET /fapi/v3/order"])

    async def test_signed_call_does_not_follow_redirects_or_retry(self) -> None:
        self.replies.append(httpx.Response(307, headers={"Location": "https://other.invalid"}))
        with self.assertRaises(AsterOrderOutcomeUnknownError):
            await self.orders.place_order(order=ORDER)
        self.replies.append(httpx.Response(504))
        with self.assertRaises(AsterUnavailableError):
            await self.account.fetch_balances()
        self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/balance"])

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
            found = await self.orders.fetch_order(symbol=SYMBOL, order_id=7)
            with self.assertRaises(ValueError):
                found.require_lookup(order=request, sent_at_milliseconds=SENT)
        self.replies.append(order_reply(**terms))
        filled = await self.orders.fetch_order(symbol=SYMBOL, order_id=7)
        filled.require_lookup(order=request, sent_at_milliseconds=SENT)
        self.assertTrue(filled.is_settled)

    async def test_uncertain_submission_is_sent_exactly_once(self) -> None:
        for response in (
            httpx.ReadTimeout("offline-marker"),
            httpx.Response(503),
            httpx.Response(503, json={"code": -1003}),
            httpx.Response(200, json={"code": -1007}),
            httpx.Response(200, json={}),
            order_reply(side="SELL"),
            order_reply(positionSide="SHORT"),
            order_reply(clientOrderId="another"),
            order_reply(origQty="2"),
            order_reply(executedQty="0.5"),
            order_reply(time=SENT - 1),
            order_reply(time=SENT + 10_001),
            order_reply(type="MARKET"),
            order_reply(origType="MARKET"),
            order_reply(price="11"),
            order_reply(timeInForce="GTC"),
            order_reply(avgPrice="NaN"),
        ):
            with self.subTest(response=type(response).__name__):
                self.calls.clear()
                self.replies.append(response)
                with self.assertRaises(AsterOrderOutcomeUnknownError) as raised:
                    await self.orders.place_order(order=ORDER)
                self.assertEqual(self.calls, ["POST /fapi/v3/order"])
                self.assertEqual(raised.exception.symbol, SYMBOL)
                self.assertEqual(raised.exception.client_order_id, ORDER.client_order_id)
                self.assertEqual(raised.exception.sent_at_milliseconds, SENT)

    async def test_signing_time_is_available_before_network_io(self) -> None:
        captured: list[int] = []

        def persist(sent_at_milliseconds: int) -> None:
            self.assertFalse(self.calls)
            captured.append(sent_at_milliseconds)

        self.replies.append(order_reply(time=None))
        placed = await self.orders.place_order(order=ORDER, on_signed=persist)
        self.assertEqual(captured, [SENT])
        self.assertEqual(self.calls, ["POST /fapi/v3/order"])
        self.assertTrue(placed.is_settled)

    async def test_failed_persistence_never_submits(self) -> None:
        def fail(sent_at_milliseconds: int) -> None:
            raise OSError(sent_at_milliseconds)

        with self.assertRaises(OSError):
            await self.orders.place_order(order=ORDER, on_signed=fail)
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
            result = await self.orders.find_order_by_client_id(symbol=SYMBOL, client_order_id=ORDER.client_order_id)
            if result is None:
                self.fail("Missing offline order")
            with self.assertRaises(ValueError):
                result.require_lookup(order=ORDER, sent_at_milliseconds=SENT)
        self.replies.append(order_reply(status="EXPIRED", executedQty="0.5"))
        partial = await self.orders.fetch_order(symbol=SYMBOL, order_id=7)
        partial.require_lookup(order=ORDER, sent_at_milliseconds=SENT)
        self.assertTrue(partial.is_settled)
        self.assertFalse(partial.is_filled)

    async def test_absence_only_follows_an_authoritative_lookup(self) -> None:
        self.replies.extend([missing_order(), httpx.Response(403, json={"code": -2013}), httpx.Response(503)])
        self.assertIsNone(
            await self.orders.find_order_by_client_id(symbol=SYMBOL, client_order_id=ORDER.client_order_id)
        )
        for failure in (AsterApiError, AsterUnavailableError):
            with self.assertRaises(failure):
                await self.orders.find_order_by_client_id(symbol=SYMBOL, client_order_id=ORDER.client_order_id)
        self.assertEqual(self.calls, ["GET /fapi/v3/order"] * 3)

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
                await self.orders.fetch_order(symbol=SYMBOL, order_id=7)
        for reply in (httpx.Response(200, json={}), order_reply(), order_reply(status="CANCELED", orderId=9)):
            self.replies.append(reply)
            with self.assertRaises(ValueError):
                await self.orders.cancel_order(symbol=SYMBOL, order_id=7)
        self.replies.append(order_reply(status="CANCELED"))
        self.assertEqual((await self.orders.cancel_order(symbol=SYMBOL, order_id=7)).order_id, 7)

    async def test_no_post_retry_and_no_signed_query_in_diagnostics(self) -> None:
        self.replies.extend([httpx.Response(400, json={"code": -5022, "msg": "offline-marker"}), order_reply()])
        with self.assertLogs("httpx", level="INFO") as logs:
            with self.assertRaises(AsterApiError) as rejected:
                await self.orders.place_order(order=ORDER)
            self.assertEqual(self.calls, ["POST /fapi/v3/order"])
            await self.orders.fetch_order(symbol=SYMBOL, order_id=7)
        self.assertEqual(rejected.exception.error_code, -5022)
        self.assertEqual(self.queries[0]["nonceWindow"], ["10000"])
        self.assertEqual(self.queries[0]["type"], ["LIMIT"])
        self.assertEqual(self.queries[1]["signature"], ["offline-marker"])
        for marker in ("offline-marker", "signature=", "nonce=", "user="):
            self.assertNotIn(marker, repr(rejected.exception) + str(logs.output))
        self.assertNotIn("offline-marker", repr(OfflineSigner().sign_request({}, user_address=ADDRESS)))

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
        for _ in range(3):
            await self.account.set_margin_type(symbol=SYMBOL, margin_type=MarginType.ISOLATED)
        with self.assertRaises(ValueError):
            await self.account.set_margin_type(symbol=SYMBOL, margin_type=MarginType.ISOLATED)
        for _ in range(2):
            with self.assertRaises(ValueError):
                await self.account.set_leverage(symbol=SYMBOL, leverage=2)
        change = await self.account.set_leverage(symbol=SYMBOL, leverage=2)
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
        self.replies.extend([httpx.ConnectError("unavailable"), httpx.Response(502), httpx.Response(503)])
        with self.assertRaises(AsterUnavailableError):
            await self.market.fetch_price(symbol=SYMBOL)
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"] * 3)

    async def test_bad_public_data_and_permanent_refusals_do_not_retry(self) -> None:
        for error, reply in (
            (AsterApiError, httpx.Response(200, json={"code": -1022})),
            (AsterApiError, httpx.Response(400, json={"code": "-1121"})),
            (AsterApiError, httpx.Response(400, json={"code": -4227})),
            (ValueError, httpx.Response(302)),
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
                    symbol=SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1
                )
        self.replies.append(httpx.Response(200, json=[row]))
        bars = await self.market.fetch_klines(
            symbol=SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1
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
        with self.assertRaises(AsterApiError):
            await self.account.fetch_commission_rate(symbol=SYMBOL)

    async def test_overlapping_limits_report_the_effective_cooldown(self) -> None:
        self.replies.extend(
            [httpx.Response(418, headers={"Retry-After": "120"}), httpx.Response(429, headers={"Retry-After": "5"})]
        )

        async def hit_limit() -> AsterRateLimitedError:
            with self.assertRaises(AsterRateLimitedError) as failed:
                await self.market.fetch_price(symbol=SYMBOL)
            return failed.exception

        async with asyncio.TaskGroup() as group:
            first = group.create_task(hit_limit())
            second = group.create_task(hit_limit())
        for error in (first.result(), second.result(), await hit_limit()):
            self.assertEqual(error.kind, RateLimitKind.IP_BAN)
            self.assertGreater(error.retry_after_seconds, 115)
        self.assertEqual(len(self.calls), 2)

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

    async def test_sessions_only_share_a_limit_on_request(self) -> None:
        limits = RateLimits()
        self.replies.extend(
            [
                httpx.Response(429, headers={"Retry-After": "60"}),
                httpx.Response(200, json={"symbol": SYMBOL, "price": "42", "time": SENT}),
            ]
        )
        for _ in range(2):
            async with open_aster(limits=limits, http_transport=httpx.MockTransport(self.respond)) as api:
                with self.assertRaises(AsterRateLimitedError):
                    await api.market.fetch_price(symbol=SYMBOL)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((await self.market.fetch_price(symbol=SYMBOL)).price, Decimal(42))
        self.assertEqual(len(self.calls), 2)

    async def test_trailing_orders_preserve_wire_names_and_small_decimal_values(self) -> None:
        self.replies.append(
            order_reply(
                status="NEW",
                executedQty="0",
                avgPrice="0",
                side="SELL",
                origQty="0.00000001",
                type="TRAILING_STOP_MARKET",
                price="0",
                timeInForce="GTC",
                priceRate="0.1",
                workingType="MARK_PRICE",
            )
        )
        await self.orders.place_order(
            order=TrailingStopOrderRequest(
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
                symbol=SYMBOL, start_time_milliseconds=5, end_time_milliseconds=1, limit=1
            )
        with self.assertRaises(ValueError):
            await self.market.fetch_funding_rates(symbol=SYMBOL, start_time_milliseconds=-1, limit=20)
        with self.assertRaises(ValueError):
            await self.market.fetch_order_book_depth(symbol=SYMBOL, limit=0)
        with self.assertRaises(ValueError):
            await self.market.fetch_klines(
                symbol=SYMBOL, interval=KlineInterval.HOUR, end_time_milliseconds=-1, limit=20
            )
        self.assertFalse(self.calls)

    async def test_invalid_symbols_and_timeouts_fail_before_io(self) -> None:
        for symbol in ("", " ABC? ", "one two", "ETHUSDT/STREAM", "---"):
            with self.assertRaises(ValueError):
                await self.market.fetch_mark(symbol=symbol)
            with self.assertRaises(ValueError):
                self.services.streams.stream_minute_klines(symbols=[symbol])
        for base_url in ("relative", "https://exchange.invalid:bad", "https://exchange.invalid/path?query"):
            with self.assertRaises(ValueError):
                async with open_aster(base_url=base_url):
                    self.fail("An invalid URL opened a client")
        for stream_url in ("ws://", "wss://exchange.invalid:bad/stream?streams=", "https://exchange.invalid"):
            with self.assertRaises(ValueError):
                async with open_aster(stream_url=stream_url):
                    self.fail("An invalid stream URL opened a client")
        with self.assertRaises(ValueError):
            async with open_aster(
                signer=OfflineSigner(),
                user_address=ADDRESS,
                base_url="http://exchange.invalid",
            ):
                self.fail("A signed session accepted plain HTTP")
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                async with open_aster(timeout_seconds=timeout):
                    self.fail("An invalid timeout opened a client")
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
