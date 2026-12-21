from collections.abc import Callable

import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.account.authentication import AsterAuthentication
from aster_futures_api.models import AsterResponse, SymbolQuery
from aster_futures_api.orders.models import (
    CancelOrderBody,
    ClientOrderQuery,
    NewOrder,
    OpenOrder,
    OrderIdentity,
    OrderQuery,
    PlacedOrder,
)

logger = structlog.get_logger(__name__)


class AsterOrdersAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient, authentication: AsterAuthentication) -> None:
        self.httpx_client = httpx_client
        self.authentication = authentication

    async def fetch_open_orders(self, *, symbol: str | None = None) -> list[OpenOrder]:
        query = SymbolQuery(symbol=symbol) if symbol is not None else None
        response = await self.httpx_client.get(
            url="/fapi/v3/openOrders", params=query.to_params() if query else None, auth=self.authentication
        )
        response.raise_for_status()
        orders = TypeAdapter(list[OpenOrder], config=AsterResponse.model_config).validate_json(response.content)
        OpenOrder.require_symbols(orders, query=query)
        logger.info("aster_open_orders_fetched", query=query, count=len(orders))
        return orders

    async def fetch_order(self, *, query: OrderQuery) -> PlacedOrder:
        response = await self.httpx_client.get(url="/fapi/v3/order", params=query.to_params(), auth=self.authentication)
        response.raise_for_status()
        order = PlacedOrder.model_validate_json(response.content)
        order.require_identity(symbol=query.symbol, order_id=query.order_id)
        logger.info("aster_order_fetched", symbol=order.symbol, order_id=order.order_id)
        return order

    async def fetch_order_by_client_id(self, *, query: ClientOrderQuery) -> PlacedOrder:
        response = await self.httpx_client.get(url="/fapi/v3/order", params=query.to_params(), auth=self.authentication)
        response.raise_for_status()
        order = PlacedOrder.model_validate_json(response.content)
        order.require_client_id(query=query)
        logger.info("aster_order_fetched_by_client_id", symbol=order.symbol, order_id=order.order_id)
        return order

    async def cancel_order(self, *, body: CancelOrderBody) -> OrderIdentity:
        response = await self.httpx_client.request(
            method="DELETE", url="/fapi/v3/order", data=body.to_data(), auth=self.authentication
        )
        response.raise_for_status()
        order = OrderIdentity.model_validate_json(response.content)
        order.require_cancellation(body=body)
        logger.info("aster_order_canceled", symbol=order.symbol, order_id=order.order_id)
        return order

    async def place_order(self, *, body: NewOrder, on_signed: Callable[[int], None] | None = None) -> PlacedOrder:
        response = await self.httpx_client.post(
            url="/fapi/v3/order", data=body.to_data(), auth=self.authentication, extensions={"on_signed": on_signed}
        )
        response.raise_for_status()
        order = PlacedOrder.model_validate_json(response.content)
        order.require_submission(
            order=body, sent_at_milliseconds=response.request.extensions.get("sent_at_milliseconds")
        )
        logger.info("aster_order_placed", symbol=order.symbol, order_id=order.order_id, status=order.status)
        return order
