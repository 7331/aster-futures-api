import httpx
import structlog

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

    async def fetch_open_orders(self) -> list[OpenOrder]:
        http_response = await self.httpx_client.get(url="/fapi/v3/openOrders")
        http_response.raise_for_status()
        open_orders = [OpenOrder.model_validate(open_order) for open_order in http_response.json()]
        logger.info("open_orders_fetched", count=len(open_orders))
        return open_orders

    async def fetch_order(self, *, query: OrderQuery | ClientOrderQuery) -> Order:
        http_response = await self.httpx_client.get(url="/fapi/v3/order", params=query.model_dump(by_alias=True))
        http_response.raise_for_status()
        order = Order.model_validate_json(http_response.content)
        logger.info("order_fetched", symbol=order.symbol, order_id=order.order_id)
        return order

    async def cancel_order(self, *, body: CancelOrderBody) -> CanceledOrder:
        http_response = await self.httpx_client.request(
            method="DELETE", url="/fapi/v3/order", data=body.model_dump(by_alias=True)
        )
        http_response.raise_for_status()
        canceled_order = CanceledOrder.model_validate_json(http_response.content)
        logger.info("order_canceled", symbol=canceled_order.symbol, order_id=canceled_order.order_id)
        return canceled_order

    async def place_order(self, *, body: NewOrder) -> Order:
        http_response = await self.httpx_client.post(
            url="/fapi/v3/order", data=body.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        order = Order.model_validate_json(http_response.content)
        logger.info("order_placed", symbol=order.symbol, order_id=order.order_id, status=order.status)
        return order
