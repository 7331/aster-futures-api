from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, PlainSerializer, StrictBool, StrictInt, model_validator

from aster_futures_api.enums import OrderSide, OrderStatus, OrderType, PositionSide
from aster_futures_api.models import (
    AsterBody,
    AsterResponse,
    NonNegativeAmount,
    PositiveAmount,
    Symbol,
    SymbolQuery,
    TimestampMilliseconds,
)
from aster_futures_api.orders.enums import TimeInForce, WorkingType

type ClientOrderID = Annotated[str, Field(pattern=r"^[.A-Za-z:/0-9_-]{1,36}$")]
type OrderAmount = Annotated[
    PositiveAmount, PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json")
]


class OrderQuery(SymbolQuery):
    order_id: StrictInt = Field(gt=0)


class ClientOrderQuery(SymbolQuery):
    client_order_id: ClientOrderID = Field(serialization_alias="origClientOrderId")


class CancelOrderBody(AsterBody):
    symbol: Symbol
    order_id: StrictInt = Field(gt=0)


class OrderRequest(AsterBody):
    symbol: Symbol
    client_order_id: ClientOrderID = Field(alias="newClientOrderId")
    side: OrderSide
    position_side: PositionSide
    quantity: OrderAmount
    response_type: Literal["RESULT"] = Field(default="RESULT", serialization_alias="newOrderRespType")
    nonce_window_milliseconds: Literal[10000] = Field(default=10000, serialization_alias="nonceWindow")


class MarketOrderRequest(OrderRequest):
    order_type: Literal[OrderType.MARKET] = Field(default=OrderType.MARKET, alias="type")


class LimitOrderRequest(OrderRequest):
    order_type: Literal[OrderType.LIMIT] = Field(default=OrderType.LIMIT, alias="type")
    price: OrderAmount
    time_in_force: TimeInForce


class TrailingStopOrderRequest(OrderRequest):
    order_type: Literal[OrderType.TRAILING_STOP_MARKET] = Field(default=OrderType.TRAILING_STOP_MARKET, alias="type")
    time_in_force: Literal[TimeInForce.GOOD_TILL_CANCEL] = TimeInForce.GOOD_TILL_CANCEL
    activation_price: OrderAmount | None = None
    callback_rate_percent: Decimal = Field(ge=Decimal("0.1"), le=5, alias="callbackRate")
    working_type: WorkingType


type NewOrder = MarketOrderRequest | LimitOrderRequest | TrailingStopOrderRequest


class OrderIdentity(AsterResponse):
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)
    symbol: Symbol
    status: OrderStatus

    def require_identity(self, *, symbol: str, order_id: int) -> None:
        if self.symbol != symbol or self.order_id != order_id:
            raise ValueError("Aster returned a different order")

    def require_client_id(self, *, query: ClientOrderQuery) -> None:
        if self.symbol != query.symbol or self.client_order_id != query.client_order_id:
            raise ValueError("Aster returned a different client order")

    def require_cancellation(self, *, body: CancelOrderBody) -> None:
        self.require_identity(symbol=body.symbol, order_id=body.order_id)
        if self.status is not OrderStatus.CANCELED:
            raise ValueError("Aster did not confirm cancellation of the requested order")


class OpenOrder(OrderIdentity):
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType = Field(alias="type")
    price: NonNegativeAmount
    original_quantity: NonNegativeAmount = Field(alias="origQty")
    stop_price: NonNegativeAmount = Field(alias="stopPrice")
    close_position: StrictBool

    @staticmethod
    def require_symbols(orders: list[OpenOrder], *, query: SymbolQuery | None) -> None:
        if query is not None and any(order.symbol != query.symbol for order in orders):
            raise ValueError("Aster returned open orders for another symbol")

    @model_validator(mode="after")
    def validate_status(self) -> Self:
        if self.status.is_final:
            raise ValueError("An open order cannot have a final status")
        return self


class PlacedOrder(OrderIdentity):
    executed_quantity: NonNegativeAmount = Field(alias="executedQty")
    average_price: NonNegativeAmount = Field(alias="avgPrice")
    order_time_milliseconds: TimestampMilliseconds | None = Field(default=None, alias="time")
    original_quantity: NonNegativeAmount | None = Field(default=None, alias="origQty")
    side: OrderSide | None = None
    position_side: PositionSide | None = None
    order_type: OrderType | None = Field(default=None, alias="type")
    original_type: OrderType | None = Field(default=None, alias="origType")
    price: NonNegativeAmount | None = None
    time_in_force: TimeInForce | None = None
    activation_price: NonNegativeAmount | None = Field(default=None, alias="activatePrice")
    callback_rate_percent: NonNegativeAmount | None = Field(default=None, alias="priceRate")
    working_type: WorkingType | None = None

    @model_validator(mode="after")
    def validate_execution(self) -> Self:
        if self.executed_quantity > 0 and self.status in {OrderStatus.NEW, OrderStatus.REJECTED}:
            raise ValueError("An unexecuted order cannot report a fill")
        if self.original_quantity is not None and self.executed_quantity > self.original_quantity:
            raise ValueError("The executed quantity exceeds the order quantity")
        if self.is_filled and (
            not self.executed_quantity or self.original_quantity not in {None, self.executed_quantity}
        ):
            raise ValueError("A filled order must execute the full quantity")
        return self

    def require_lookup(self, *, order: NewOrder, sent_at_milliseconds: int) -> None:
        if self.order_time_milliseconds is None:
            raise ValueError("The lookup is missing the order time")
        self.require_submission(order=order, sent_at_milliseconds=sent_at_milliseconds)

    def require_submission(self, *, order: NewOrder, sent_at_milliseconds: int | None) -> None:
        if self.symbol != order.symbol or self.client_order_id != order.client_order_id:
            raise ValueError("Aster acknowledged a different order")
        if (
            sent_at_milliseconds is not None
            and self.order_time_milliseconds is not None
            and not (
                sent_at_milliseconds
                <= self.order_time_milliseconds
                <= sent_at_milliseconds + order.nonce_window_milliseconds
            )
        ):
            raise ValueError("The order time falls outside the submission window")
        if self.side is not order.side or self.position_side is not order.position_side:
            raise ValueError("Aster did not confirm the requested side and position")
        if self.original_quantity != order.quantity:
            raise ValueError("Aster did not confirm the requested quantity")
        if (self.original_type or self.order_type) is not order.order_type:
            raise ValueError("Aster did not confirm the requested order type")
        if order.order_type is OrderType.MARKET and self.order_type is not OrderType.MARKET:
            raise ValueError("Aster did not confirm the market order type")
        if order.order_type is OrderType.LIMIT and (
            self.order_type is not order.order_type
            or self.price != order.price
            or self.time_in_force is not order.time_in_force
        ):
            raise ValueError("Aster did not confirm the limit order terms")
        if order.order_type is OrderType.TRAILING_STOP_MARKET and (
            self.order_type not in {OrderType.TRAILING_STOP_MARKET, OrderType.MARKET}
            or self.time_in_force is not order.time_in_force
            or self.callback_rate_percent != order.callback_rate_percent
            or self.working_type is not order.working_type
            or (order.activation_price is not None and self.activation_price != order.activation_price)
        ):
            raise ValueError("Aster did not confirm the trailing stop terms")

    @property
    def is_final(self) -> bool:
        return self.status.is_final

    @property
    def is_resting(self) -> bool:
        return not self.status.is_final

    @property
    def is_filled(self) -> bool:
        return self.status is OrderStatus.FILLED

    @property
    def is_settled(self) -> bool:
        return self.is_final and (self.executed_quantity == 0 or self.average_price > 0)
