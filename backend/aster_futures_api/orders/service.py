from decimal import Decimal
from enum import StrEnum

import httpx
import structlog

from aster_futures_api.orders.models import (
    CanceledOrder,
    ClientOrderQuery,
    NewOrder,
    OpenOrder,
    Order,
    OrderQuery,
)

logger = structlog.get_logger(__name__)


class OrdersAPI:
    """Submit orders and read or cancel them through the account's HTTP client."""

    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_open_orders(self) -> list[OpenOrder]:
        http_response = await self.httpx_client.get(url="/fapi/v3/openOrders")
        logger.info("fetch_open_orders", response=http_response.text)
        http_response.raise_for_status()
        return [OpenOrder.model_validate(open_order) for open_order in http_response.json()]

    async def fetch_order(self, *, query: OrderQuery | ClientOrderQuery) -> Order:
        parameters = query.model_dump(by_alias=True)
        http_response = await self.httpx_client.get(url="/fapi/v3/order", params=parameters)
        logger.info("fetch_order", query=parameters, response=http_response.text)
        http_response.raise_for_status()
        return Order.model_validate_json(http_response.content)

    async def cancel_order(self, *, body: OrderQuery) -> CanceledOrder:
        form = body.model_dump(by_alias=True)
        http_response = await self.httpx_client.request(method="DELETE", url="/fapi/v3/order", data=form)
        logger.info("cancel_order", body=form, response=http_response.text)
        http_response.raise_for_status()
        return CanceledOrder.model_validate_json(http_response.content)

    async def place_order(self, *, body: NewOrder) -> Order:
        form = body.model_dump(by_alias=True, exclude_none=True)
        # Prices and quantities use fixed point, even when Decimal would print an exponent.
        for field, value in form.items():
            match value:
                case Decimal() if field in {"quantity", "price", "stopPrice", "activationPrice"}:
                    form[field] = format(value, "f")
                case Decimal() | StrEnum():
                    form[field] = str(value)
        http_response = await self.httpx_client.post(url="/fapi/v3/order", data=form)
        logger.info("place_order", body=form, response=http_response.text)
        http_response.raise_for_status()
        return Order.model_validate_json(http_response.content)
