from collections.abc import Callable

from pydantic import TypeAdapter
import structlog

from aster_futures_api.account.authentication import SignedClient
from aster_futures_api.enums import ExchangeCode, OrderStatus
from aster_futures_api.models import AsterResponse, normalize_symbol
from aster_futures_api.orders.models import (
    ORDER_NONCE_WINDOW_MILLISECONDS,
    NewOrder,
    OpenOrder,
    OrderIdentity,
    PlacedOrder,
)
from aster_futures_api.responses import AsterApiError, AsterUnavailableError, RateLimits

log = structlog.get_logger(__name__)
OPEN_ORDERS = TypeAdapter(list[OpenOrder], config=AsterResponse.model_config)
ORDER_PATH = "/fapi/v3/order"


class AsterOrderOutcomeUnknownError(AsterApiError):
    def __init__(
        self, *, symbol: str, client_order_id: str, sent_at_milliseconds: int, cause: Exception | None = None
    ) -> None:
        super().__init__(
            "Order outcome unknown. Check the original client order ID before sending another order.",
            status_code=cause.status_code if isinstance(cause, AsterApiError) else None,
            error_code=cause.error_code if isinstance(cause, AsterApiError) else None,
        )
        self.symbol = symbol
        self.client_order_id = client_order_id
        self.sent_at_milliseconds = sent_at_milliseconds
        self.cause = cause


class AsterOrdersAPI:
    def __init__(self, *, httpx_client: SignedClient, limits: RateLimits) -> None:
        self.httpx_client = httpx_client
        self.limits = limits

    async def fetch_open_orders(self, *, symbol: str | None = None) -> list[OpenOrder]:
        requested = normalize_symbol(symbol) if symbol is not None else None
        data = await self.httpx_client.send_signed(
            "/fapi/v3/openOrders",
            method="GET",
            parameters={"symbol": requested} if requested else {},
            limits=self.limits,
        )
        orders = OPEN_ORDERS.validate_python(data)
        if requested is not None and any(order.symbol != requested for order in orders):
            raise ValueError("Aster returned open orders for another symbol")
        log.debug("aster_open_orders_fetched", symbol=requested, count=len(orders))
        return orders

    async def fetch_order(self, *, symbol: str, order_id: int) -> PlacedOrder:
        if order_id <= 0:
            raise ValueError("Expected a positive order ID")
        symbol = normalize_symbol(symbol)
        data = await self.httpx_client.send_signed(
            ORDER_PATH,
            method="GET",
            parameters={"symbol": symbol, "orderId": str(order_id)},
            limits=self.limits,
        )
        order = PlacedOrder.model_validate(data)
        if order.symbol != symbol or order.order_id != order_id:
            raise ValueError("Aster returned a different order")
        log.debug("aster_order_fetched", symbol=symbol, order_id=order_id)
        return order

    async def find_order_by_client_id(self, *, symbol: str, client_order_id: str) -> PlacedOrder | None:
        if not client_order_id.strip():
            raise ValueError("Expected a client order ID")
        symbol = normalize_symbol(symbol)
        try:
            data = await self.httpx_client.send_signed(
                ORDER_PATH,
                method="GET",
                parameters={"symbol": symbol, "origClientOrderId": client_order_id},
                limits=self.limits,
            )
        except AsterApiError as error:
            if error.error_code == ExchangeCode.ORDER_NOT_FOUND and error.status_code in {200, 400}:
                return None
            raise
        order = PlacedOrder.model_validate(data)
        if order.symbol != symbol or order.client_order_id != client_order_id:
            raise ValueError("Aster returned a different client order")
        log.debug("aster_order_found", symbol=symbol, order_id=order.order_id)
        return order

    async def cancel_order(self, *, symbol: str, order_id: int) -> OrderIdentity:
        if order_id <= 0:
            raise ValueError("Expected a positive order ID")
        symbol = normalize_symbol(symbol)
        data = await self.httpx_client.send_signed(
            ORDER_PATH,
            method="DELETE",
            parameters={"symbol": symbol, "orderId": str(order_id)},
            limits=self.limits,
        )
        result = OrderIdentity.model_validate(data)
        if result.symbol != symbol or result.order_id != order_id or result.status is not OrderStatus.CANCELED:
            raise ValueError("Aster did not confirm cancellation of the requested order")
        log.info("aster_order_canceled", symbol=symbol, order_id=order_id)
        return result

    async def place_order(self, *, order: NewOrder, on_signed: Callable[[int], None] | None = None) -> PlacedOrder:
        self.limits.require_order_capacity()
        parameters = order.to_parameters()
        parameters["newOrderRespType"] = "RESULT"
        parameters["nonceWindow"] = str(ORDER_NONCE_WINDOW_MILLISECONDS)
        signed = self.httpx_client.sign(parameters)
        sent_at_milliseconds = signed.nonce_microseconds // 1_000
        if on_signed is not None:
            on_signed(sent_at_milliseconds)
        try:
            data = await self.httpx_client.send_signed(ORDER_PATH, method="POST", parameters=signed, limits=self.limits)
            result = PlacedOrder.model_validate(data)
            result.require_submission(order=order, sent_at_milliseconds=sent_at_milliseconds)
        except (AsterUnavailableError, ValueError, TimeoutError) as error:
            log.warning("aster_order_unconfirmed", symbol=order.symbol, client_order_id=order.client_order_id)
            raise AsterOrderOutcomeUnknownError(
                symbol=order.symbol,
                client_order_id=order.client_order_id,
                sent_at_milliseconds=sent_at_milliseconds,
                cause=error,
            ) from error
        log.info("aster_order_placed", symbol=order.symbol, order_id=result.order_id, status=result.status)
        return result
