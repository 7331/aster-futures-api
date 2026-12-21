import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.models import Query
from aster_futures_api.orders.models import (
    CanceledOrder,
    CancelOrderBody,
    ClientOrderQuery,
    NewOrder,
    OpenOrder,
    Order,
    OrderQuery,
)

logger = structlog.get_logger(__name__)


class OrdersAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_open_orders(self, *, symbol: str | None = None) -> list[OpenOrder]:
        query = Query(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/openOrders", params=query.to_params())
        response.raise_for_status()
        orders = TypeAdapter(list[OpenOrder]).validate_json(response.content)
        logger.info("open_orders_fetched", query=query, count=len(orders))
        return orders

    async def fetch_order(self, *, query: OrderQuery | ClientOrderQuery) -> Order:
        response = await self.httpx_client.get(url="/fapi/v3/order", params=query.to_params())
        response.raise_for_status()
        order = Order.model_validate_json(response.content)
        logger.info("order_fetched", query=query, order_id=order.order_id)
        return order

    async def cancel_order(self, *, body: CancelOrderBody) -> CanceledOrder:
        response = await self.httpx_client.request(method="DELETE", url="/fapi/v3/order", data=body.to_data())
        response.raise_for_status()
        order = CanceledOrder.model_validate_json(response.content)
        logger.info("order_canceled", body=body)
        return order

    async def place_order(self, *, body: NewOrder) -> Order:
        response = await self.httpx_client.post(url="/fapi/v3/order", data=body.to_data())
        response.raise_for_status()
        order = Order.model_validate_json(response.content)
        logger.info("order_placed", symbol=order.symbol, order_id=order.order_id, status=order.status)
        return order
