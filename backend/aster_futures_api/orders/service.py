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
        logger.info("fetch_open_orders", response=http_response.text)
        http_response.raise_for_status()
        return [OpenOrder.model_validate(open_order) for open_order in http_response.json()]

    async def fetch_order(self, *, query: OrderQuery | ClientOrderQuery) -> Order:
        http_response = await self.httpx_client.get(url="/fapi/v3/order", params=query.model_dump(by_alias=True))
        logger.info("fetch_order", query=query.model_dump(by_alias=True), response=http_response.text)
        http_response.raise_for_status()
        return Order.model_validate_json(http_response.content)

    async def cancel_order(self, *, body: CancelOrderBody) -> CanceledOrder:
        http_response = await self.httpx_client.request(
            method="DELETE", url="/fapi/v3/order", data=body.model_dump(by_alias=True)
        )
        logger.info("cancel_order", body=body.model_dump(by_alias=True), response=http_response.text)
        http_response.raise_for_status()
        return CanceledOrder.model_validate_json(http_response.content)

    async def place_order(self, *, body: NewOrder) -> Order:
        http_response = await self.httpx_client.post(
            url="/fapi/v3/order", data=body.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        logger.info(
            "place_order",
            body=body.model_dump(mode="json", by_alias=True, exclude_none=True),
            response=http_response.text,
        )
        http_response.raise_for_status()
        return Order.model_validate_json(http_response.content)
