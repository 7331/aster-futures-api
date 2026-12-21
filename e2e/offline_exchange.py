import asyncio
from collections import deque
from collections.abc import Mapping
from decimal import Decimal
from typing import Final, override
import unittest
from urllib.parse import parse_qs, urlencode

from aster_futures_api import (
    AsterApiError,
    AsterInputError,
    AsterNotExecutedError,
    AsterOrderOutcomeUnknownError,
    AsterRateLimitedError,
    AsterRequestRejectedError,
    AsterResponseError,
    AsterUnavailableError,
    KlineInterval,
    LimitOrderRequest,
    LimitOrderSizing,
    MarketOrderRequest,
    OrderSide,
    Position,
    PositionSide,
    RateLimitKind,
    RateLimits,
    SentOrderOutcome,
    SentOrderResolution,
    SignedRequest,
    TimeInForce,
    TrailingStopOrderRequest,
    WorkingType,
    open_aster,
    open_aster_account,
)
import httpx
from pydantic import SecretStr, ValidationError

ADDRESS: Final = "0x" + "0" * 40
SYMBOL: Final = "TESTUSDT"
VISIBILITY_MILLISECONDS: Final = 13_000
SENT: Final = 1_700_000_000_000
ORDER: Final = LimitOrderRequest(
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
            open_aster_account(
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

    async def test_unconfirmed_submission_keeps_identity_after_failed_lookup(self) -> None:
        for failure in (
            httpx.Response(403),
            httpx.Response(403, json={"code": -2013}),
            httpx.Response(200, json={"code": -1022}),
            httpx.Response(200, json={"code": None}),
            httpx.Response(503),
            httpx.Response(200, json={}),
            httpx.ReadTimeout("offline-marker"),
            order_reply(symbol="OTHERUSDT"),
            order_reply(clientOrderId="another"),
            order_reply(time=None),
            order_reply(time=SENT - 1),
            order_reply(status="UNKNOWN"),
            order_reply(executedQty="-1"),
            order_reply(executedQty="2"),
            order_reply(origQty="2"),
            order_reply(side="SELL"),
            order_reply(positionSide="SHORT"),
            order_reply(status="REJECTED"),
            order_reply(status="NEW"),
            order_reply(avgPrice="NaN"),
            httpx.Response(429),
        ):
            with self.subTest(failure=type(failure).__name__):
                self.calls.clear()
                self.replies.extend([httpx.Response(503), failure])
                with self.assertRaises(AsterOrderOutcomeUnknownError) as raised:
                    await self.orders.place_order(ORDER)
                self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/order"])
                self.assertEqual(raised.exception.symbol, SYMBOL)
                self.assertEqual(raised.exception.client_order_id, ORDER.client_order_id)
                self.assertEqual(raised.exception.sent_at_milliseconds, SENT)
                self.assertEqual(self.queries[-1]["origClientOrderId"], [ORDER.client_order_id])

    async def test_failed_or_misaddressed_submission_reconciles_without_resending(self) -> None:
        for initial in (
            httpx.ReadError("offline-marker"),
            httpx.Response(503, json={"code": -1003}),
            httpx.Response(200, json={"orderId": "offline-marker"}),
            httpx.Response(200, json={"code": -1007}),
            order_reply(clientOrderId="other"),
            order_reply(executedQty="3"),
            order_reply(side="SELL"),
            order_reply(symbol="OTHERUSDT"),
        ):
            self.calls.clear()
            self.replies.extend([initial, order_reply(status="EXPIRED", executedQty="0.5")])
            found = await self.orders.place_order(ORDER)
            self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/order"])
            self.assertTrue(found.is_settled)
            self.assertFalse(found.is_filled)
            self.assertEqual(found.executed_quantity, Decimal("0.5"))
            self.assertIs(SentOrderResolution.get_outcome(found), SentOrderOutcome.EXECUTED)
            with self.assertRaises(ValidationError):
                SentOrderResolution(outcome=SentOrderOutcome.NOT_FILLED, order=found)

    async def test_new_lookup_after_deadline_catches_late_fill(self) -> None:
        self.replies.extend(
            [
                httpx.Response(503),
                missing_order(),
                httpx.Response(200, json={"serverTime": SENT + 13_000}),
                order_reply(),
            ]
        )
        found = await self.orders.place_order(ORDER)
        self.assertTrue(found.is_filled)
        self.assertEqual(
            self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/order", "GET /fapi/v3/time", "GET /fapi/v3/order"]
        )

    async def test_absence_requires_deadline_and_authoritative_reply(self) -> None:
        for age, expected in ((12_999, AsterOrderOutcomeUnknownError), (13_000, AsterNotExecutedError)):
            self.replies.extend(
                [httpx.Response(503), missing_order(), httpx.Response(200, json={"serverTime": SENT + age})]
            )
            if age >= VISIBILITY_MILLISECONDS:
                self.replies.append(missing_order())
            with self.assertRaises(expected):
                await self.orders.place_order(ORDER)
            self.assertFalse(self.replies)

    async def test_market_order_does_not_invent_a_fill_or_a_rejection(self) -> None:
        self.replies.extend([order_reply(status="NEW", executedQty="0", avgPrice="0"), httpx.Response(403)])
        with self.assertRaises(AsterOrderOutcomeUnknownError):
            await self.orders.place_order(
                MarketOrderRequest(
                    symbol=SYMBOL,
                    side=OrderSide.SELL,
                    position_side=PositionSide.LONG,
                    quantity=Decimal(1),
                    client_order_id=ORDER.client_order_id,
                )
            )
        self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/order"])

    async def test_settlement_checks_the_original_request_again(self) -> None:
        request = MarketOrderRequest(
            symbol=SYMBOL,
            side=OrderSide.SELL,
            position_side=PositionSide.LONG,
            quantity=Decimal(1),
            client_order_id=ORDER.client_order_id,
        )
        for result in (
            order_reply(time=None),
            order_reply(time=SENT - 1),
            order_reply(executedQty="2"),
            order_reply(side="BUY"),
        ):
            self.calls.clear()
            self.replies.extend([order_reply(status="NEW", executedQty="0", avgPrice="0"), result])
            with self.assertRaises(AsterOrderOutcomeUnknownError):
                await self.orders.place_order(request)
            self.assertEqual(self.calls, ["POST /fapi/v3/order", "GET /fapi/v3/order"])

    async def test_order_and_cancellation_must_match(self) -> None:
        for reply in (order_reply(orderId=8), order_reply(symbol="OTHERUSDT")):
            self.replies.append(reply)
            with self.assertRaises(AsterResponseError):
                await self.orders.get_order(SYMBOL, order_id=7)
        for reply in (httpx.Response(200, json={}), order_reply(), order_reply(status="CANCELED", orderId=9)):
            self.replies.append(reply)
            with self.assertRaises(AsterResponseError):
                await self.orders.cancel_order(SYMBOL, order_id=7)
        self.replies.append(order_reply(status="CANCELED"))
        self.assertEqual((await self.orders.cancel_order(SYMBOL, order_id=7)).order_id, 7)

    async def test_no_post_retry_and_no_signed_query_in_diagnostics(self) -> None:
        self.replies.extend([httpx.Response(400, json={"code": -5022, "msg": "offline-marker"}), order_reply()])
        with self.assertLogs("httpx", level="INFO") as logs:
            with self.assertRaises(AsterRequestRejectedError) as rejected:
                await self.orders.place_order(ORDER)
            self.assertEqual(self.calls, ["POST /fapi/v3/order"])
            await self.orders.get_order(SYMBOL, order_id=7)
        self.assertEqual(rejected.exception.error_code, -5022)
        self.assertEqual(self.queries[0]["nonceWindow"], ["10000"])
        self.assertEqual(self.queries[0]["type"], ["LIMIT"])
        self.assertEqual(self.queries[1]["signature"], ["offline-marker"])
        for marker in ("offline-marker", "signature=", "nonce=", "user="):
            self.assertNotIn(marker, repr(rejected.exception) + str(logs.output))
        self.assertNotIn("offline-marker", repr(OfflineSigner().sign_request({}, user_address=ADDRESS)))

    async def test_malformed_confirmation_and_missing_position_cannot_verify_leverage(self) -> None:
        for responses in (
            [{}],
            [{"code": 200}, {"leverage": 2, "symbol": "OTHERUSDT"}],
            [{"code": 200}, {"leverage": 3, "symbol": SYMBOL}],
            *(
                [{"code": 200}, {"leverage": 2, "symbol": SYMBOL}, rows]
                for rows in (
                    [],
                    [position_row(symbol="OTHERUSDT")],
                    [position_row(positionSide="BOTH")],
                    [position_row(marginType="cross")],
                    [position_row(leverage="1")],
                )
            ),
        ):
            self.replies.extend(httpx.Response(200, json=body) for body in responses)
            with self.assertRaises(AsterResponseError):
                await self.account.prepare_isolated_leverage(SYMBOL, leverage=2, position_side=PositionSide.LONG)
            self.assertFalse(self.replies)
        self.replies.extend(
            [
                httpx.Response(400, json={"code": -4046}),
                httpx.Response(200, json={"symbol": SYMBOL, "leverage": 2}),
                httpx.Response(200, json=[position_row()]),
            ]
        )
        positions = await self.account.prepare_isolated_leverage(SYMBOL, leverage=2, position_side=PositionSide.LONG)
        self.assertEqual(len(positions), 1)

    async def test_missing_side_is_distinct_from_a_flat_position(self) -> None:
        for size, direction in (("2", 1), ("0", 0), ("-1", -1)):
            self.assertEqual(
                Position.model_validate(position_row(positionSide="BOTH", positionAmt=size)).direction, direction
            )
        for rows in ([], [position_row(positionSide="BOTH")], [position_row(), position_row()]):
            self.replies.append(httpx.Response(200, json=rows))
            with self.assertRaises(AsterResponseError):
                await self.account.get_held_quantity(SYMBOL, position_side=PositionSide.LONG)
        self.replies.append(httpx.Response(200, json=[position_row()]))
        self.assertEqual(await self.account.get_held_quantity(SYMBOL, position_side=PositionSide.LONG), 0)

    async def test_transient_public_reads_retry_with_a_bound(self) -> None:
        self.replies.extend([httpx.ConnectError("unavailable"), httpx.Response(502), httpx.Response(503)])
        with self.assertRaises(AsterUnavailableError):
            await self.market.get_price(SYMBOL)
        self.assertEqual(self.calls, ["GET /fapi/v3/ticker/price"] * 3)

    async def test_bad_public_data_and_permanent_refusals_do_not_retry(self) -> None:
        for error, reply in (
            (AsterRequestRejectedError, httpx.Response(200, json={"code": -1022})),
            (AsterRequestRejectedError, httpx.Response(400, json={"code": "-1121"})),
            (AsterNotExecutedError, httpx.Response(400, json={"code": -4227})),
            (AsterResponseError, httpx.Response(302)),
            (AsterResponseError, httpx.Response(200, json={"symbol": "ELSE", "time": SENT, "price": "1"})),
            (AsterResponseError, httpx.Response(200, json={"symbol": SYMBOL, "time": SENT, "price": "NaN"})),
            (
                AsterResponseError,
                httpx.Response(200, json={"symbol": SYMBOL, "time": SENT, "price": "1", "code": True}),
            ),
            (AsterResponseError, httpx.Response(200, json={"symbol": SYMBOL, "time": SENT, "price": "1", "code": "?"})),
        ):
            self.calls.clear()
            self.replies.append(reply)
            with self.assertRaises(error):
                await self.market.get_price(SYMBOL)
            self.assertEqual(len(self.calls), 1)

    async def test_invalid_rows_and_types_fail_at_the_boundary(self) -> None:
        row = [SENT, "1", "2", "1", "1", "0", SENT + 59_999, "0", 0, "0", "0", "0"]
        for malformed in (row[:-1], [*row, "0"], [True, *row[1:]], [SENT, "bad", *row[2:]]):
            self.replies.append(httpx.Response(200, json=[malformed]))
            with self.assertRaises(AsterResponseError):
                await self.market.list_klines(
                    SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1
                )
        self.replies.append(httpx.Response(200, json=[row]))
        bars = await self.market.list_klines(SYMBOL, interval=KlineInterval.MINUTE, end_time_milliseconds=SENT, limit=1)
        self.assertEqual(bars[0].close, Decimal(1))

    async def test_directory_has_one_loader_and_no_cross_session_data(self) -> None:
        self.replies.append(listing_reply())
        async with asyncio.TaskGroup() as group:
            requests = [group.create_task(self.market.get_symbol(" testusdt ")) for _ in range(5)]
        listing = requests[0].result()
        self.assertTrue(all(task.result() is listing for task in requests))
        with self.assertRaises(AsterInputError):
            await self.market.get_symbol("MISSING")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(listing.tags, ("example",))
        self.assertEqual(listing.rules.get_buy_price_cap(Decimal(70)), Decimal(50))
        self.assertEqual(listing.rules.floor_quantity(Decimal("0.39")), Decimal("0.3"))
        self.assertEqual(listing.rules.floor_market_quantity(Decimal("0.39")), Decimal("0.2"))
        self.replies.append(listing_reply(step="0"))
        async with open_aster(http_transport=httpx.MockTransport(self.respond)) as independent:
            with self.assertRaises(AsterResponseError):
                await independent.get_symbol_rules(SYMBOL)
        with self.assertRaises(AsterApiError):
            await independent.get_exchange_information()
        self.assertIs(await self.market.get_symbol(SYMBOL), listing)
        self.assertEqual(len(self.calls), 2)

    async def test_one_cold_miss_and_no_silent_fee_fallback(self) -> None:
        self.replies.append(listing_reply())
        with self.assertRaises(AsterInputError):
            await self.market.get_symbol("MISSING")
        self.assertEqual(len(self.calls), 1)
        self.replies.append(
            httpx.Response(200, json={"symbol": SYMBOL, "makerCommissionRate": "0", "takerCommissionRate": "0.001"})
        )
        async with asyncio.TaskGroup() as group:
            for _ in range(5):
                group.create_task(self.account.get_commission_rate(SYMBOL))
        self.assertEqual(len(self.calls), 2)
        self.account.commissions[SYMBOL].expires_at = 0
        self.replies.append(httpx.Response(403))
        with self.assertRaises(AsterRequestRejectedError):
            await self.account.get_commission_rate(SYMBOL)

    async def test_overlapping_limits_report_the_effective_cooldown(self) -> None:
        self.replies.extend(
            [httpx.Response(418, headers={"Retry-After": "120"}), httpx.Response(429, headers={"Retry-After": "5"})]
        )

        async def hit_limit() -> AsterRateLimitedError:
            with self.assertRaises(AsterRateLimitedError) as failed:
                await self.market.get_price(SYMBOL)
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
            with self.assertRaises(AsterInputError):
                rules.floor_quantity_for_notional(value, price=Decimal(1))
            with self.assertRaises(AsterInputError):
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
            async with open_aster(limits=limits, http_transport=httpx.MockTransport(self.respond)) as market:
                with self.assertRaises(AsterRateLimitedError):
                    await market.get_price(SYMBOL)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((await self.market.get_price(SYMBOL)).price, Decimal(42))
        self.assertEqual(len(self.calls), 2)

    async def test_trailing_orders_preserve_wire_names_and_small_decimal_values(self) -> None:
        self.replies.append(order_reply(status="NEW", executedQty="0", avgPrice="0"))
        await self.orders.place_order(
            TrailingStopOrderRequest(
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
        with self.assertRaises(AsterInputError):
            await self.market.list_aggregate_trades(SYMBOL, start_time_milliseconds=5, end_time_milliseconds=1, limit=1)
        with self.assertRaises(AsterInputError):
            await self.market.list_funding_rates(SYMBOL, start_time_milliseconds=-1, limit=20)
        with self.assertRaises(AsterInputError):
            await self.market.get_order_book_depth(SYMBOL, limit=0)
        with self.assertRaises(AsterInputError):
            await self.market.list_klines(SYMBOL, interval=KlineInterval.HOUR, end_time_milliseconds=-1, limit=20)
        self.assertFalse(self.calls)

    async def test_invalid_symbols_and_timeouts_fail_before_io(self) -> None:
        for symbol in ("", " ABC? ", "one two", "ETHUSDT/STREAM", "---"):
            with self.assertRaises(AsterInputError):
                await self.market.get_mark(symbol)
            with self.assertRaises(AsterInputError):
                self.market.streams.stream_minute_klines([symbol])
        for base_url in ("relative", "https://exchange.invalid:bad", "https://exchange.invalid/path?query"):
            with self.assertRaises(AsterInputError):
                async with open_aster(base_url=base_url):
                    self.fail("An invalid URL opened a client")
        for stream_url in ("ws://", "wss://exchange.invalid:bad/stream?streams=", "https://exchange.invalid"):
            with self.assertRaises(AsterInputError):
                async with open_aster(stream_url=stream_url):
                    self.fail("An invalid stream URL opened a client")
        with self.assertRaises(AsterInputError):
            async with open_aster_account(
                signer=OfflineSigner(), user_address=ADDRESS, base_url="http://exchange.invalid"
            ):
                self.fail("A signed session accepted plain HTTP")
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(AsterInputError):
                async with open_aster(timeout_seconds=timeout):
                    self.fail("An invalid timeout opened a client")
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
