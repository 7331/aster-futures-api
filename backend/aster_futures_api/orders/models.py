from decimal import Decimal
from typing import Literal

from pydantic import Field, field_serializer

from aster_futures_api.enums import OrderSide, OrderStatus, OrderType, PositionSide
from aster_futures_api.models import AsterModel
from aster_futures_api.orders.enums import TimeInForce, WorkingType


class OrderQuery(AsterModel):
    symbol: str
    order_id: int


class ClientOrderQuery(AsterModel):
    symbol: str
    client_order_id: str = Field(alias="origClientOrderId")


class CancelOrderBody(AsterModel):
    symbol: str
    order_id: int


class OrderBody(AsterModel):
    symbol: str
    client_order_id: str = Field(alias="newClientOrderId")
    side: OrderSide
    position_side: PositionSide
    quantity: Decimal
    response_type: Literal["RESULT"] = Field("RESULT", alias="newOrderRespType")
    nonce_microseconds: int | None = Field(None, alias="nonce")
    nonce_window_milliseconds: int = Field(10000, alias="nonceWindow")

    @field_serializer(
        "quantity",
        "price",
        "activation_price",
        "stop_price",
        check_fields=False,
        when_used="json-unless-none",
    )
    def serialize_amount(self, amount: Decimal) -> str:
        return format(amount, "f")


class MarketOrderBody(OrderBody):
    order_type: Literal[OrderType.MARKET] = Field(OrderType.MARKET, alias="type")


class LimitOrderBody(OrderBody):
    order_type: Literal[OrderType.LIMIT] = Field(OrderType.LIMIT, alias="type")
    price: Decimal
    time_in_force: TimeInForce


class StopMarketOrderBody(OrderBody):
    order_type: Literal[OrderType.STOP_MARKET] = Field(OrderType.STOP_MARKET, alias="type")
    time_in_force: Literal[TimeInForce.GOOD_TILL_CANCEL] = TimeInForce.GOOD_TILL_CANCEL
    stop_price: Decimal
    working_type: WorkingType


class TrailingStopOrderBody(OrderBody):
    order_type: Literal[OrderType.TRAILING_STOP_MARKET] = Field(OrderType.TRAILING_STOP_MARKET, alias="type")
    time_in_force: Literal[TimeInForce.GOOD_TILL_CANCEL] = TimeInForce.GOOD_TILL_CANCEL
    activation_price: Decimal | None = None
    callback_rate_percent: Decimal = Field(alias="callbackRate")
    working_type: WorkingType


type NewOrder = MarketOrderBody | LimitOrderBody | StopMarketOrderBody | TrailingStopOrderBody


class CanceledOrder(AsterModel):
    symbol: str
    order_id: int
    client_order_id: str
    status: Literal[OrderStatus.CANCELED]


class OpenOrder(AsterModel):
    symbol: str
    order_id: int
    client_order_id: str
    status: OrderStatus
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType = Field(alias="type")
    price: Decimal
    original_quantity: Decimal = Field(alias="origQty")
    stop_price: Decimal
    close_position: bool


class Order(AsterModel):
    symbol: str
    order_id: int
    client_order_id: str
    status: OrderStatus
    executed_quantity: Decimal = Field(alias="executedQty")
    average_price: Decimal = Field(alias="avgPrice")
    order_time_milliseconds: int | None = Field(None, alias="time")
    original_quantity: Decimal = Field(alias="origQty")
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType = Field(alias="type")
    original_type: OrderType | None = Field(None, alias="origType")
    price: Decimal | None = None
    stop_price: Decimal | None = None
    time_in_force: TimeInForce | None = None
    activation_price: Decimal | None = Field(None, alias="activatePrice")
    callback_rate_percent: Decimal | None = Field(None, alias="priceRate")
    working_type: WorkingType | None = None
