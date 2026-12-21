from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, PlainSerializer, StrictBool, StrictInt, ValidationInfo, model_validator

from aster_futures_api.enums import AsterOrderSide, AsterOrderStatus, AsterOrderType, AsterPositionSide
from aster_futures_api.models import (
    AsterBody,
    AsterNonNegativeAmount,
    AsterPositiveAmount,
    AsterSymbol,
    AsterSymbolQuery,
    AsterSymbolResponse,
    AsterTimestampMilliseconds,
)
from aster_futures_api.orders.enums import AsterTimeInForce, AsterWorkingType

type AsterClientOrderID = Annotated[str, Field(pattern=r"^[.A-Za-z:/0-9_-]{1,36}$")]
type AsterOrderAmount = Annotated[
    AsterPositiveAmount, PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json")
]


class AsterOrderQuery(AsterSymbolQuery):
    order_id: StrictInt = Field(gt=0)


class AsterClientOrderQuery(AsterSymbolQuery):
    client_order_id: AsterClientOrderID = Field(serialization_alias="origClientOrderId")


class AsterCancelOrderBody(AsterBody):
    symbol: AsterSymbol
    order_id: StrictInt = Field(gt=0)


class AsterOrderBody(AsterBody):
    symbol: AsterSymbol
    client_order_id: AsterClientOrderID = Field(alias="newClientOrderId")
    side: AsterOrderSide
    position_side: AsterPositionSide
    quantity: AsterOrderAmount
    response_type: Literal["RESULT"] = Field(default="RESULT", serialization_alias="newOrderRespType")
    nonce_microseconds: StrictInt | None = Field(default=None, gt=0, serialization_alias="nonce", repr=False)
    nonce_window_milliseconds: Literal[10000] = Field(default=10000, serialization_alias="nonceWindow")


class AsterMarketOrderBody(AsterOrderBody):
    order_type: Literal[AsterOrderType.MARKET] = Field(default=AsterOrderType.MARKET, alias="type")


class AsterLimitOrderBody(AsterOrderBody):
    order_type: Literal[AsterOrderType.LIMIT] = Field(default=AsterOrderType.LIMIT, alias="type")
    price: AsterOrderAmount
    time_in_force: AsterTimeInForce


class AsterTrailingStopOrderBody(AsterOrderBody):
    order_type: Literal[AsterOrderType.TRAILING_STOP_MARKET] = Field(
        default=AsterOrderType.TRAILING_STOP_MARKET, alias="type"
    )
    time_in_force: Literal[AsterTimeInForce.GOOD_TILL_CANCEL] = AsterTimeInForce.GOOD_TILL_CANCEL
    activation_price: AsterOrderAmount | None = None
    callback_rate_percent: Decimal = Field(ge=Decimal("0.1"), le=5, alias="callbackRate")
    working_type: AsterWorkingType


type AsterNewOrderBody = AsterMarketOrderBody | AsterLimitOrderBody | AsterTrailingStopOrderBody


class AsterOrderIdentity(AsterSymbolResponse):
    order_id: StrictInt = Field(gt=0)
    client_order_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_identity(self, info: ValidationInfo) -> Self:
        match info.context:
            case AsterOrderQuery(order_id=expected) | AsterCancelOrderBody(order_id=expected) if (
                self.order_id != expected
            ):
                raise ValueError("Aster returned a different order")
            case AsterClientOrderQuery(client_order_id=expected) | AsterOrderBody(client_order_id=expected) if (
                self.client_order_id != expected
            ):
                raise ValueError("Aster returned a different client order")
        return self


class AsterCanceledOrder(AsterOrderIdentity):
    status: Literal[AsterOrderStatus.CANCELED]


class AsterOpenOrder(AsterOrderIdentity):
    status: Literal[AsterOrderStatus.NEW, AsterOrderStatus.PARTIALLY_FILLED]
    side: AsterOrderSide
    position_side: AsterPositionSide
    order_type: AsterOrderType = Field(alias="type")
    price: AsterNonNegativeAmount
    original_quantity: AsterNonNegativeAmount = Field(alias="origQty")
    stop_price: AsterNonNegativeAmount = Field(alias="stopPrice")
    close_position: StrictBool


class AsterPlacedOrder(AsterOrderIdentity):
    status: AsterOrderStatus
    executed_quantity: AsterNonNegativeAmount = Field(alias="executedQty")
    average_price: AsterNonNegativeAmount = Field(alias="avgPrice")
    order_time_milliseconds: AsterTimestampMilliseconds | None = Field(default=None, alias="time")
    original_quantity: AsterPositiveAmount = Field(alias="origQty")
    side: AsterOrderSide
    position_side: AsterPositionSide
    order_type: AsterOrderType = Field(alias="type")
    original_type: AsterOrderType | None = Field(default=None, alias="origType")
    price: AsterNonNegativeAmount | None = None
    time_in_force: AsterTimeInForce | None = None
    activation_price: AsterNonNegativeAmount | None = Field(default=None, alias="activatePrice")
    callback_rate_percent: AsterNonNegativeAmount | None = Field(default=None, alias="priceRate")
    working_type: AsterWorkingType | None = None

    @model_validator(mode="after")
    def validate_execution(self) -> Self:
        if self.executed_quantity > 0 and self.status in {AsterOrderStatus.NEW, AsterOrderStatus.REJECTED}:
            raise ValueError("An unexecuted order cannot report a fill")
        if self.executed_quantity > self.original_quantity:
            raise ValueError("The executed quantity exceeds the order quantity")
        if self.status is AsterOrderStatus.FILLED and self.executed_quantity != self.original_quantity:
            raise ValueError("A filled order must execute the full quantity")
        return self


class AsterOrderDetails(AsterPlacedOrder):
    order_time_milliseconds: AsterTimestampMilliseconds = Field(alias="time")
