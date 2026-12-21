import asyncio

import structlog

from aster_futures_api.configuration import (
    MARKET_SETTLEMENT_SECONDS,
    ORDER_NONCE_WINDOW_MILLISECONDS,
    ORDER_QUERY_PAUSE_SECONDS,
    ORDER_RESOLUTION_SECONDS,
    ORDER_VISIBILITY_MARGIN_MILLISECONDS,
)
from aster_futures_api.infrastructure.aster_api.account_client import AccountClient
from aster_futures_api.infrastructure.aster_api.schemas import (
    AsterApiError,
    AsterInputError,
    AsterNotExecutedError,
    AsterResponseError,
    AsterUnavailableError,
    ExchangeCode,
    LimitOrderRequest,
    MarketOrderRequest,
    OpenOrder,
    OrderIdentity,
    OrderRequest,
    OrderType,
    PlacedOrder,
    TrailingStopOrderRequest,
    normalize_symbol,
)
from aster_futures_api.trading.schemas import AsterOrderOutcomeUnknownError, SentOrderOutcome, SentOrderResolution

log = structlog.get_logger(__name__)


class OrderService:
    def __init__(self, *, client: AccountClient) -> None:
        self.client = client

    async def list_open_orders(self, *, symbol: str | None = None) -> list[OpenOrder]:
        return await self.client.list_open_orders(symbol=symbol)

    async def get_order(self, symbol: str, *, order_id: int) -> PlacedOrder:
        if order_id <= 0:
            raise AsterInputError("Expected a positive order ID")
        return await self.client.get_order(symbol, order_id=order_id)

    async def find_order_by_client_id(self, symbol: str, *, client_order_id: str) -> PlacedOrder | None:
        if not client_order_id.strip():
            raise AsterInputError("Expected a client order ID")
        return await self.client.find_order_by_client_id(symbol, client_order_id=client_order_id)

    async def cancel_order(self, symbol: str, *, order_id: int) -> OrderIdentity:
        if order_id <= 0:
            raise AsterInputError("Expected a positive order ID")
        return await self.client.cancel_order(symbol, order_id=order_id)

    async def resolve_sent_order(
        self, symbol: str, *, client_order_id: str, sent_at_milliseconds: int
    ) -> SentOrderResolution:
        symbol = normalize_symbol(symbol)
        if sent_at_milliseconds <= 0 or not client_order_id.strip():
            raise AsterInputError("Expected the original client order ID and submission time")
        try:
            async with asyncio.timeout(ORDER_RESOLUTION_SECONDS):
                return await self.check_sent_order(
                    symbol, client_order_id=client_order_id, sent_at_milliseconds=sent_at_milliseconds
                )
        except (AsterApiError, TimeoutError) as error:
            raise AsterOrderOutcomeUnknownError(
                symbol=symbol,
                client_order_id=client_order_id,
                sent_at_milliseconds=sent_at_milliseconds,
                cause=None if isinstance(error, TimeoutError) else error,
            ) from error

    async def check_sent_order(
        self, symbol: str, *, client_order_id: str, sent_at_milliseconds: int
    ) -> SentOrderResolution:
        found = await self.client.find_order_by_client_id(symbol, client_order_id=client_order_id)
        if found is None:
            server_time = await self.client.transport.get_server_time_milliseconds()
            deadline = sent_at_milliseconds + ORDER_NONCE_WINDOW_MILLISECONDS + ORDER_VISIBILITY_MARGIN_MILLISECONDS
            if server_time < deadline:
                return SentOrderResolution(outcome=SentOrderOutcome.UNRESOLVED, order=None)
            found = await self.client.find_order_by_client_id(symbol, client_order_id=client_order_id)
            if found is None:
                return SentOrderResolution(outcome=SentOrderOutcome.NOT_FILLED, order=None)
        found.require_lookup_time(sent_at_milliseconds)
        return SentOrderResolution(outcome=SentOrderResolution.get_outcome(found), order=found)

    async def place_order(
        self, order: MarketOrderRequest | LimitOrderRequest | TrailingStopOrderRequest
    ) -> PlacedOrder:
        signed = self.client.sign_order(order)
        sent_at_milliseconds = signed.nonce_microseconds // 1_000
        try:
            placed = await self.client.submit_order(signed)
            placed.require_submission(order, sent_at_milliseconds=sent_at_milliseconds)
        except (AsterUnavailableError, AsterResponseError) as error:
            log.warning(
                "aster_order_lookup_required",
                symbol=order.symbol,
                client_order_id=order.client_order_id,
                status_code=error.status_code,
                error_code=error.error_code,
            )
            resolution = await self.resolve_sent_order(
                order.symbol, client_order_id=order.client_order_id, sent_at_milliseconds=sent_at_milliseconds
            )
            if resolution.order is None:
                if resolution.outcome is SentOrderOutcome.NOT_FILLED:
                    raise AsterNotExecutedError(
                        "Order absent after the acceptance window", error_code=ExchangeCode.ORDER_NOT_FOUND
                    ) from error
                raise AsterOrderOutcomeUnknownError(
                    symbol=order.symbol,
                    client_order_id=order.client_order_id,
                    sent_at_milliseconds=sent_at_milliseconds,
                    cause=error,
                ) from error
            placed = resolution.order
            try:
                placed.require_submission(order, sent_at_milliseconds=sent_at_milliseconds)
            except AsterResponseError as mismatch:
                raise AsterOrderOutcomeUnknownError(
                    symbol=order.symbol,
                    client_order_id=order.client_order_id,
                    sent_at_milliseconds=sent_at_milliseconds,
                    cause=mismatch,
                ) from mismatch
        if order.order_type is OrderType.MARKET and not placed.is_settled:
            return await self.wait_for_settlement(
                order, order_id=placed.order_id, sent_at_milliseconds=sent_at_milliseconds
            )
        return placed

    async def wait_for_settlement(
        self, order: OrderRequest, *, order_id: int, sent_at_milliseconds: int
    ) -> PlacedOrder:
        try:
            async with asyncio.timeout(MARKET_SETTLEMENT_SECONDS):
                while True:
                    await asyncio.sleep(ORDER_QUERY_PAUSE_SECONDS)
                    found = await self.get_order(order.symbol, order_id=order_id)
                    found.require_lookup_time(sent_at_milliseconds)
                    found.require_submission(order, sent_at_milliseconds=sent_at_milliseconds)
                    if found.is_settled:
                        return found
        except (AsterApiError, TimeoutError) as error:
            raise AsterOrderOutcomeUnknownError(
                symbol=order.symbol,
                client_order_id=order.client_order_id,
                sent_at_milliseconds=sent_at_milliseconds,
                cause=None if isinstance(error, TimeoutError) else error,
            ) from error
