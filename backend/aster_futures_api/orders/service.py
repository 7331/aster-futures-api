import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.client import require_credentials
from aster_futures_api.models import AsterResponse, AsterSymbolQuery
from aster_futures_api.orders.models import (
    AsterCanceledOrder,
    AsterCancelOrderBody,
    AsterClientOrderQuery,
    AsterNewOrderBody,
    AsterOpenOrder,
    AsterOrderDetails,
    AsterOrderQuery,
    AsterPlacedOrder,
)

logger = structlog.get_logger(__name__)


class AsterOrdersAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client
        self.authentication = httpx_client.auth or require_credentials

    async def fetch_open_orders(self, *, symbol: str | None = None) -> list[AsterOpenOrder]:
        query = AsterSymbolQuery(symbol=symbol) if symbol is not None else None
        response = await self.httpx_client.get(
            url="/fapi/v3/openOrders", params=query.to_params() if query else None, auth=self.authentication
        )
        response.raise_for_status()
        orders = TypeAdapter(list[AsterOpenOrder], config=AsterResponse.model_config).validate_json(
            response.content, context=query
        )
        logger.info("aster_open_orders_fetched", query=query, count=len(orders))
        return orders

    async def fetch_order(self, *, query: AsterOrderQuery) -> AsterOrderDetails:
        response = await self.httpx_client.get(url="/fapi/v3/order", params=query.to_params(), auth=self.authentication)
        response.raise_for_status()
        order = AsterOrderDetails.model_validate_json(response.content, context=query)
        logger.info("aster_order_fetched", symbol=order.symbol, order_id=order.order_id)
        return order

    async def fetch_order_by_client_id(self, *, query: AsterClientOrderQuery) -> AsterOrderDetails:
        response = await self.httpx_client.get(url="/fapi/v3/order", params=query.to_params(), auth=self.authentication)
        response.raise_for_status()
        order = AsterOrderDetails.model_validate_json(response.content, context=query)
        logger.info("aster_order_fetched_by_client_id", symbol=order.symbol, order_id=order.order_id)
        return order

    async def cancel_order(self, *, body: AsterCancelOrderBody) -> AsterCanceledOrder:
        response = await self.httpx_client.request(
            method="DELETE", url="/fapi/v3/order", data=body.to_data(), auth=self.authentication
        )
        response.raise_for_status()
        order = AsterCanceledOrder.model_validate_json(response.content, context=body)
        logger.info("aster_order_canceled", symbol=order.symbol, order_id=order.order_id)
        return order

    async def place_order(self, *, body: AsterNewOrderBody) -> AsterPlacedOrder:
        response = await self.httpx_client.post(url="/fapi/v3/order", data=body.to_data(), auth=self.authentication)
        response.raise_for_status()
        order = AsterPlacedOrder.model_validate_json(response.content, context=body)
        logger.info("aster_order_placed", symbol=order.symbol, order_id=order.order_id, status=order.status)
        return order
