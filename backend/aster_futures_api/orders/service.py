import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.models import OptionalSymbolQuery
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
        query = OptionalSymbolQuery(symbol=symbol)
        http_response = await self.httpx_client.get(
            url="/fapi/v3/openOrders", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        open_orders = TypeAdapter(list[OpenOrder]).validate_json(http_response.content)
        logger.info("open_orders_fetched", symbol=query.symbol, count=len(open_orders))
        return open_orders

    async def fetch_order(self, *, query: OrderQuery | ClientOrderQuery) -> Order:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/order", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        order = Order.model_validate_json(http_response.content)
        logger.info("order_fetched", symbol=query.symbol, order_id=order.order_id)
        return order

    async def cancel_order(self, *, body: CancelOrderBody) -> CanceledOrder:
        http_response = await self.httpx_client.request(
            method="DELETE", url="/fapi/v3/order", data=body.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        canceled_order = CanceledOrder.model_validate_json(http_response.content)
        logger.info("order_canceled", symbol=body.symbol, order_id=body.order_id)
        return canceled_order

    async def place_order(self, *, body: NewOrder) -> Order:
        http_response = await self.httpx_client.post(
            url="/fapi/v3/order", data=body.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        placed_order = Order.model_validate_json(http_response.content)
        logger.info(
            "order_placed", symbol=placed_order.symbol, order_id=placed_order.order_id, status=placed_order.status
        )
        return placed_order
