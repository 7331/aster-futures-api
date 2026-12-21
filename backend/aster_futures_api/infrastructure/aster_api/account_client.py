from collections.abc import Callable
from decimal import Decimal
from typing import Final

from pydantic import TypeAdapter

from aster_futures_api.configuration import ORDER_NONCE_WINDOW_MILLISECONDS
from aster_futures_api.infrastructure.aster_api.authentication import RequestSigner
from aster_futures_api.infrastructure.aster_api.schemas import (
    AssetBalance,
    AsterRequestRejectedError,
    AsterResponseError,
    CommissionRate,
    Confirmation,
    ExchangeCode,
    LeverageChange,
    LimitOrderRequest,
    MarginType,
    MarketOrderRequest,
    OpenOrder,
    OrderIdentity,
    OrderStatus,
    PlacedOrder,
    Position,
    SignedRequest,
    SymbolLeverageBrackets,
    TrailingStopOrderRequest,
    UserTrade,
    normalize_symbol,
)
from aster_futures_api.infrastructure.aster_api.transport import AsterTransport

BALANCES: Final = TypeAdapter(list[AssetBalance])
POSITIONS: Final = TypeAdapter(list[Position])
OPEN_ORDERS: Final = TypeAdapter(list[OpenOrder])
USER_TRADES: Final = TypeAdapter(list[UserTrade])
LEVERAGE_BRACKETS: Final = TypeAdapter(tuple[SymbolLeverageBrackets, ...])
ORDER_PATH: Final = "/fapi/v3/order"


class AccountClient:
    def __init__(self, *, transport: AsterTransport, signer: RequestSigner, user_address: str) -> None:
        self.transport = transport
        self.signer = signer
        self.user_address = user_address

    async def send_signed[Result](
        self,
        path: str,
        *,
        method: str,
        parameters: dict[str, str],
        parse: Callable[[bytes], Result],
    ) -> Result:
        signed = self.signer.sign_request(parameters, user_address=self.user_address)
        return await self.transport.send_signed(path, method=method, query=signed.query, parse=parse)

    async def list_balances(self) -> list[AssetBalance]:
        return await self.send_signed("/fapi/v3/balance", method="GET", parameters={}, parse=BALANCES.validate_json)

    async def list_positions(self, *, symbol: str | None = None) -> list[Position]:
        requested = normalize_symbol(symbol) if symbol is not None else None
        rows = await self.send_signed(
            "/fapi/v3/positionRisk",
            method="GET",
            parameters={"symbol": requested} if requested else {},
            parse=POSITIONS.validate_json,
        )
        if requested is not None and (not rows or any(row.symbol != requested for row in rows)):
            raise AsterResponseError("Expected position data for the requested symbol")
        return rows

    async def get_commission_rate(self, symbol: str) -> CommissionRate:
        rate = await self.send_signed(
            "/fapi/v3/commissionRate",
            method="GET",
            parameters={"symbol": symbol},
            parse=CommissionRate.model_validate_json,
        )
        if rate.symbol != symbol:
            raise AsterResponseError("Commission rate belongs to another symbol")
        return rate

    async def read_leverage_brackets(self) -> tuple[SymbolLeverageBrackets, ...]:
        return await self.send_signed(
            "/fapi/v3/leverageBrackets", method="GET", parameters={}, parse=LEVERAGE_BRACKETS.validate_json
        )

    async def list_trades(
        self, symbol: str, *, limit: int, start_time_milliseconds: int | None = None
    ) -> list[UserTrade]:
        parameters = {"symbol": normalize_symbol(symbol), "limit": str(limit)}
        if start_time_milliseconds is not None:
            parameters["startTime"] = str(start_time_milliseconds)
        trades = await self.send_signed(
            "/fapi/v3/userTrades", method="GET", parameters=parameters, parse=USER_TRADES.validate_json
        )
        if any(trade.symbol != parameters["symbol"] for trade in trades):
            raise AsterResponseError("Aster returned trades for another symbol")
        return trades

    async def set_margin_type(self, symbol: str, *, margin_type: MarginType) -> None:
        try:
            await self.send_signed(
                "/fapi/v3/marginType",
                method="POST",
                parameters={"symbol": symbol, "marginType": margin_type.value},
                parse=Confirmation.model_validate_json,
            )
        except AsterRequestRejectedError as error:
            if error.error_code != ExchangeCode.MARGIN_TYPE_ALREADY_SET or error.status_code not in {200, 400}:
                raise

    async def set_leverage(self, symbol: str, *, leverage: int) -> None:
        change = await self.send_signed(
            "/fapi/v3/leverage",
            method="POST",
            parameters={"symbol": symbol, "leverage": str(leverage)},
            parse=LeverageChange.model_validate_json,
        )
        if change.symbol != symbol or change.leverage != leverage:
            raise AsterResponseError("Aster did not confirm the requested symbol and leverage")

    async def list_open_orders(self, *, symbol: str | None = None) -> list[OpenOrder]:
        requested = normalize_symbol(symbol) if symbol is not None else None
        orders = await self.send_signed(
            "/fapi/v3/openOrders",
            method="GET",
            parameters={"symbol": requested} if requested else {},
            parse=OPEN_ORDERS.validate_json,
        )
        if requested is not None and any(order.symbol != requested for order in orders):
            raise AsterResponseError("Aster returned open orders for another symbol")
        return orders

    async def get_order(self, symbol: str, *, order_id: int) -> PlacedOrder:
        symbol = normalize_symbol(symbol)
        order = await self.send_signed(
            ORDER_PATH,
            method="GET",
            parameters={"symbol": symbol, "orderId": str(order_id)},
            parse=PlacedOrder.model_validate_json,
        )
        if order.symbol != symbol or order.order_id != order_id:
            raise AsterResponseError("Aster returned a different order")
        return order

    async def find_order_by_client_id(self, symbol: str, *, client_order_id: str) -> PlacedOrder | None:
        symbol = normalize_symbol(symbol)
        try:
            order = await self.send_signed(
                ORDER_PATH,
                method="GET",
                parameters={"symbol": symbol, "origClientOrderId": client_order_id},
                parse=PlacedOrder.model_validate_json,
            )
        except AsterRequestRejectedError as error:
            if error.error_code == ExchangeCode.ORDER_NOT_FOUND and error.status_code in {200, 400}:
                return None
            raise
        if order.symbol != symbol or order.client_order_id != client_order_id:
            raise AsterResponseError("Aster returned a different client order")
        return order

    async def cancel_order(self, symbol: str, *, order_id: int) -> OrderIdentity:
        symbol = normalize_symbol(symbol)
        result = await self.send_signed(
            ORDER_PATH,
            method="DELETE",
            parameters={"symbol": symbol, "orderId": str(order_id)},
            parse=OrderIdentity.model_validate_json,
        )
        if result.symbol != symbol or result.order_id != order_id or result.status is not OrderStatus.CANCELED:
            raise AsterResponseError("Aster did not confirm cancellation of the requested order")
        return result

    def sign_order(self, order: MarketOrderRequest | LimitOrderRequest | TrailingStopOrderRequest) -> SignedRequest:
        parameters = {
            key: format(value, "f") if isinstance(value, Decimal) else str(value)
            for key, value in order.model_dump(by_alias=True, exclude_none=True).items()
        }
        parameters["newOrderRespType"] = "RESULT"
        parameters["nonceWindow"] = str(ORDER_NONCE_WINDOW_MILLISECONDS)
        return self.signer.sign_request(parameters, user_address=self.user_address)

    async def submit_order(self, signed: SignedRequest) -> PlacedOrder:
        return await self.transport.send_signed(
            ORDER_PATH, method="POST", query=signed.query, parse=PlacedOrder.model_validate_json
        )
