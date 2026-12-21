from decimal import Decimal
from typing import Literal

from pydantic import Field, PositiveInt, StrictBool, StrictInt, field_serializer

from aster_futures_api.enums import OrderSide, OrderStatus, OrderType, PositionSide
from aster_futures_api.models import AsterModel, Symbol, SymbolQuery
from aster_futures_api.orders.enums import TimeInForce, WorkingType


class OrderQuery(SymbolQuery):
    order_id: PositiveInt


class ClientOrderQuery(SymbolQuery):
    client_order_id: str = Field(pattern=r"^[.A-Za-z:/0-9_-]{1,36}$", serialization_alias="origClientOrderId")


class CancelOrderBody(AsterModel, extra="forbid", strict=True, frozen=True):
    symbol: Symbol
    order_id: PositiveInt


class OrderBody(AsterModel, extra="forbid", strict=True, frozen=True):
    symbol: Symbol
    client_order_id: str = Field(pattern=r"^[.A-Za-z:/0-9_-]{1,36}$", serialization_alias="newClientOrderId")
    side: OrderSide
    position_side: PositionSide
    quantity: Decimal = Field(gt=0)
    response_type: Literal["RESULT"] = Field("RESULT", serialization_alias="newOrderRespType")
    nonce_microseconds: PositiveInt | None = Field(None, serialization_alias="nonce", repr=False)
    nonce_window_milliseconds: Literal[10000] = Field(10000, serialization_alias="nonceWindow")

    @field_serializer("quantity", "price", "activation_price", check_fields=False, when_used="json-unless-none")
    def serialize_amount(self, amount: Decimal) -> str:
        return format(amount, "f")


class MarketOrderBody(OrderBody):
    order_type: Literal[OrderType.MARKET] = Field(OrderType.MARKET, serialization_alias="type")


class LimitOrderBody(OrderBody):
    order_type: Literal[OrderType.LIMIT] = Field(OrderType.LIMIT, serialization_alias="type")
    price: Decimal = Field(gt=0)
    time_in_force: TimeInForce


class TrailingStopOrderBody(OrderBody):
    order_type: Literal[OrderType.TRAILING_STOP_MARKET] = Field(
        OrderType.TRAILING_STOP_MARKET, serialization_alias="type"
    )
    time_in_force: Literal[TimeInForce.GOOD_TILL_CANCEL] = TimeInForce.GOOD_TILL_CANCEL
    activation_price: Decimal | None = Field(None, gt=0)
    callback_rate_percent: Decimal = Field(ge=Decimal("0.1"), le=5, serialization_alias="callbackRate")
    working_type: WorkingType


type NewOrder = MarketOrderBody | LimitOrderBody | TrailingStopOrderBody


class CanceledOrder(AsterModel):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)
    status: Literal[OrderStatus.CANCELED]


class OpenOrder(AsterModel):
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


class Order(AsterModel):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)
    status: OrderStatus
    executed_quantity: Decimal = Field(validation_alias="executedQty", ge=0)
    average_price: Decimal = Field(validation_alias="avgPrice", ge=0)
    order_time_milliseconds: StrictInt | None = Field(None, validation_alias="time", gt=0)
    original_quantity: Decimal = Field(validation_alias="origQty", gt=0)
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType = Field(validation_alias="type")
    original_type: OrderType | None = Field(None, validation_alias="origType")
    price: Decimal | None = Field(None, ge=0)
    time_in_force: TimeInForce | None = None
    activation_price: Decimal | None = Field(None, validation_alias="activatePrice", ge=0)
    callback_rate_percent: Decimal | None = Field(None, validation_alias="priceRate", ge=0)
    working_type: WorkingType | None = None
