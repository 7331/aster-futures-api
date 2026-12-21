from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, PlainSerializer, StrictBool, StrictInt

from aster_futures_api.enums import OrderSide, OrderStatus, OrderType, PositionSide
from aster_futures_api.models import Body, Query, Response, Symbol
from aster_futures_api.orders.enums import TimeInForce, WorkingType


class OrderQuery(Query):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)


class ClientOrderQuery(Query):
    symbol: Symbol
    client_order_id: str = Field(pattern=r"^[.A-Za-z:/0-9_-]{1,36}$", serialization_alias="origClientOrderId")


class CancelOrderBody(Body):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)


type OrderAmount = Annotated[
    Decimal, Field(gt=0), PlainSerializer(lambda amount: format(amount, "f"), return_type=str, when_used="json")
]


class OrderBody(Body):
    symbol: Symbol
    client_order_id: str = Field(pattern=r"^[.A-Za-z:/0-9_-]{1,36}$", serialization_alias="newClientOrderId")
    side: OrderSide
    position_side: PositionSide
    quantity: OrderAmount
    response_type: Literal["RESULT"] = Field(default="RESULT", serialization_alias="newOrderRespType")
    nonce_microseconds: StrictInt | None = Field(default=None, gt=0, serialization_alias="nonce", repr=False)
    nonce_window_milliseconds: Literal[10000] = Field(default=10000, serialization_alias="nonceWindow")


class MarketOrderBody(OrderBody):
    order_type: Literal[OrderType.MARKET] = Field(default=OrderType.MARKET, serialization_alias="type")


class LimitOrderBody(OrderBody):
    order_type: Literal[OrderType.LIMIT] = Field(default=OrderType.LIMIT, serialization_alias="type")
    price: OrderAmount
    time_in_force: TimeInForce


class TrailingStopOrderBody(OrderBody):
    order_type: Literal[OrderType.TRAILING_STOP_MARKET] = Field(
        default=OrderType.TRAILING_STOP_MARKET, serialization_alias="type"
    )
    time_in_force: Literal[TimeInForce.GOOD_TILL_CANCEL] = TimeInForce.GOOD_TILL_CANCEL
    activation_price: OrderAmount | None = None
    callback_rate_percent: Decimal = Field(ge=Decimal("0.1"), le=5, serialization_alias="callbackRate")
    working_type: WorkingType


type NewOrder = MarketOrderBody | LimitOrderBody | TrailingStopOrderBody


class CanceledOrder(Response):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)
    status: Literal[OrderStatus.CANCELED]


class OpenOrder(Response):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)
    status: Literal[OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED]
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType = Field(validation_alias="type")
    price: Decimal = Field(ge=0)
    original_quantity: Decimal = Field(validation_alias="origQty", ge=0)
    stop_price: Decimal = Field(ge=0)
    close_position: StrictBool


class Order(Response):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)
    status: OrderStatus
    executed_quantity: Decimal = Field(validation_alias="executedQty", ge=0)
    average_price: Decimal = Field(validation_alias="avgPrice", ge=0)
    order_time_milliseconds: StrictInt | None = Field(default=None, validation_alias="time", gt=0)
    original_quantity: Decimal = Field(validation_alias="origQty", gt=0)
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType = Field(validation_alias="type")
    original_type: OrderType | None = Field(default=None, validation_alias="origType")
    price: Decimal | None = Field(default=None, ge=0)
    time_in_force: TimeInForce | None = None
    activation_price: Decimal | None = Field(default=None, validation_alias="activatePrice", ge=0)
    callback_rate_percent: Decimal | None = Field(default=None, validation_alias="priceRate", ge=0)
    working_type: WorkingType | None = None
