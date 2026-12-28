from unittest import IsolatedAsyncioTestCase
from urllib.parse import parse_qsl

from aster_futures_api.orders.models import (
    ClientOrderQuery,
    LimitOrderBody,
    MarketOrderBody,
    OrderQuery,
    StopMarketOrderBody,
    TrailingStopOrderBody,
)
from aster_futures_api.orders.service import OrdersAPI
import httpx
from structlog.testing import capture_logs


class OrderContracts(IsolatedAsyncioTestCase):
    def respond(self, request: httpx.Request) -> httpx.Response:
        self.submitted = dict(parse_qsl(request.content.decode(), keep_blank_values=True))
        return httpx.Response(
            200,
            json={
                "orderId": 7,
                "symbol": self.submitted["symbol"],
                "clientOrderId": self.submitted["newClientOrderId"],
                "side": self.submitted["side"],
                "positionSide": self.submitted["positionSide"],
                "type": self.submitted["type"],
                "origQty": self.submitted["quantity"],
                "executedQty": "0",
                "avgPrice": "0",
                "status": "NEW",
            },
        )

    async def test_order_fields_and_precision_match_the_log(self) -> None:
        identity = {"symbol": "TESTUSDT", "newClientOrderId": "example", "quantity": "0.00000001000"}
        buy = {"side": "BUY", "positionSide": "SHORT"}
        sell = {"side": "SELL", "positionSide": "LONG"}
        trailing = {"type": "TRAILING_STOP_MARKET", "callbackRate": "0.100", "workingType": "MARK_PRICE"}
        orders = (
            (MarketOrderBody, {**buy, "type": "MARKET"}),
            (LimitOrderBody, {**buy, "type": "LIMIT", "price": "0.00000000120", "timeInForce": "IOC"}),
            (
                StopMarketOrderBody,
                {
                    **sell,
                    "type": "STOP_MARKET",
                    "stopPrice": "0.00000000340",
                    "timeInForce": "GTC",
                    "workingType": "CONTRACT_PRICE",
                },
            ),
            (TrailingStopOrderBody, {**sell, **trailing, "timeInForce": "GTC"}),
            (TrailingStopOrderBody, {**sell, **trailing, "timeInForce": "GTC", "activationPrice": "0.000000000650"}),
        )
        async with httpx.AsyncClient(
            base_url="https://exchange.invalid", transport=httpx.MockTransport(self.respond)
        ) as client:
            service = OrdersAPI(httpx_client=client)
            for model, terms in orders:
                with self.subTest(terms=terms), capture_logs() as entries:
                    body = model.model_validate({**identity, **terms})
                    reply = await service.place_order(body=body)
                    expected = {**identity, **terms, "newOrderRespType": "RESULT", "nonceWindow": 10000}
                    self.assertEqual(self.submitted, {key: str(value) for key, value in expected.items()})
                    self.assertEqual(entries[0]["body"], expected)
                    self.assertEqual(
                        (reply.side, reply.position_side, reply.original_quantity),
                        (body.side, body.position_side, body.quantity),
                    )

    def test_numeric_and_client_identifiers_use_their_own_fields(self) -> None:
        order = OrderQuery(symbol="TESTUSDT", order_id=7)
        self.assertEqual(order.model_dump(by_alias=True), {"symbol": "TESTUSDT", "orderId": 7})
        query = ClientOrderQuery(symbol="TESTUSDT", client_order_id="example")
        self.assertEqual(query.model_dump(by_alias=True), {"symbol": "TESTUSDT", "origClientOrderId": "example"})
