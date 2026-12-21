from enum import StrEnum
from typing import Self

from pydantic import model_validator

from aster_futures_api.infrastructure.aster_api.schemas import AsterApiError, AsterModel, PlacedOrder


class AsterOrderOutcomeUnknownError(AsterApiError):
    def __init__(
        self, *, symbol: str, client_order_id: str, sent_at_milliseconds: int, cause: AsterApiError | None = None
    ) -> None:
        super().__init__(
            "Order outcome unknown. Reconcile this client order ID before sending another order.",
            status_code=cause.status_code if cause else None,
            error_code=cause.error_code if cause else None,
        )
        self.symbol = symbol
        self.client_order_id = client_order_id
        self.sent_at_milliseconds = sent_at_milliseconds


class SentOrderOutcome(StrEnum):
    EXECUTED = "executed"
    NOT_FILLED = "not_filled"
    UNRESOLVED = "unresolved"


class SentOrderResolution(AsterModel):
    outcome: SentOrderOutcome
    order: PlacedOrder | None

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:
        if self.order is None:
            if self.outcome is SentOrderOutcome.EXECUTED:
                raise ValueError("An execution needs a matching order")
        elif self.outcome != self.get_outcome(self.order):
            raise ValueError("The outcome conflicts with the exchange order")
        return self

    @staticmethod
    def get_outcome(order: PlacedOrder) -> SentOrderOutcome:
        if not order.is_settled:
            return SentOrderOutcome.UNRESOLVED
        return SentOrderOutcome.EXECUTED if order.executed_quantity > 0 else SentOrderOutcome.NOT_FILLED
