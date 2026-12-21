from pydantic import TypeAdapter
import structlog

from aster_futures_api.account.authentication import SignedClient
from aster_futures_api.account.enums import MarginType
from aster_futures_api.account.models import (
    AssetBalance,
    CommissionRate,
    LeverageChange,
    Position,
    SymbolLeverageBrackets,
    UserTrade,
)
from aster_futures_api.enums import ExchangeCode
from aster_futures_api.models import AsterResponse, normalize_symbol
from aster_futures_api.responses import AsterApiError, RateLimits

log = structlog.get_logger(__name__)
BALANCES = TypeAdapter(list[AssetBalance], config=AsterResponse.model_config)
POSITIONS = TypeAdapter(list[Position], config=AsterResponse.model_config)
USER_TRADES = TypeAdapter(list[UserTrade], config=AsterResponse.model_config)
LEVERAGE_BRACKETS = TypeAdapter(tuple[SymbolLeverageBrackets, ...], config=AsterResponse.model_config)


class AsterAccountAPI:
    def __init__(self, *, httpx_client: SignedClient, limits: RateLimits) -> None:
        self.httpx_client = httpx_client
        self.limits = limits

    async def fetch_balances(self) -> list[AssetBalance]:
        data = await self.httpx_client.send_signed("/fapi/v3/balance", method="GET", parameters={}, limits=self.limits)
        balances = BALANCES.validate_python(data)
        log.debug("aster_balances_fetched", count=len(balances))
        return balances

    async def fetch_positions(self, *, symbol: str | None = None) -> list[Position]:
        requested = normalize_symbol(symbol) if symbol is not None else None
        data = await self.httpx_client.send_signed(
            "/fapi/v3/positionRisk",
            method="GET",
            parameters={"symbol": requested} if requested else {},
            limits=self.limits,
        )
        positions = POSITIONS.validate_python(data)
        if not positions or (requested is not None and any(row.symbol != requested for row in positions)):
            raise ValueError("Expected position information for the requested account and symbol")
        log.debug("aster_positions_fetched", symbol=requested, count=len(positions))
        return positions

    async def fetch_commission_rate(self, *, symbol: str) -> CommissionRate:
        symbol = normalize_symbol(symbol)
        data = await self.httpx_client.send_signed(
            "/fapi/v3/commissionRate",
            method="GET",
            parameters={"symbol": symbol},
            limits=self.limits,
        )
        rate = CommissionRate.model_validate(data)
        if rate.symbol != symbol:
            raise ValueError("Commission rate belongs to another symbol")
        log.debug("aster_commission_rate_fetched", symbol=symbol)
        return rate

    async def fetch_leverage_brackets(self) -> tuple[SymbolLeverageBrackets, ...]:
        data = await self.httpx_client.send_signed(
            "/fapi/v3/leverageBrackets", method="GET", parameters={}, limits=self.limits
        )
        brackets = LEVERAGE_BRACKETS.validate_python(data)
        log.debug("aster_leverage_brackets_fetched", count=len(brackets))
        return brackets

    async def fetch_trades(
        self, *, symbol: str, limit: int, start_time_milliseconds: int | None = None
    ) -> list[UserTrade]:
        if limit <= 0 or (start_time_milliseconds is not None and start_time_milliseconds < 0):
            raise ValueError("Expected a positive trade limit and a nonnegative start time")
        symbol = normalize_symbol(symbol)
        parameters = {"symbol": symbol, "limit": str(limit)}
        if start_time_milliseconds is not None:
            parameters["startTime"] = str(start_time_milliseconds)
        data = await self.httpx_client.send_signed(
            "/fapi/v3/userTrades", method="GET", parameters=parameters, limits=self.limits
        )
        trades = USER_TRADES.validate_python(data)
        if any(trade.symbol != symbol for trade in trades):
            raise ValueError("Aster returned trades for another symbol")
        log.debug("aster_trades_fetched", symbol=symbol, count=len(trades))
        return trades

    async def set_margin_type(self, *, symbol: str, margin_type: MarginType) -> None:
        symbol = normalize_symbol(symbol)
        try:
            data = await self.httpx_client.send_signed(
                "/fapi/v3/marginType",
                method="POST",
                parameters={"symbol": symbol, "marginType": margin_type.value},
                limits=self.limits,
            )
        except AsterApiError as error:
            if error.error_code != ExchangeCode.MARGIN_TYPE_ALREADY_SET or error.status_code not in {200, 400}:
                raise
        else:
            if not isinstance(data, dict) or "code" not in data:
                raise ValueError("Aster did not confirm the requested margin type")
        log.info("aster_margin_type_set", symbol=symbol, margin_type=margin_type)

    async def set_leverage(self, *, symbol: str, leverage: int) -> LeverageChange:
        if leverage <= 0:
            raise ValueError("Expected positive leverage")
        symbol = normalize_symbol(symbol)
        data = await self.httpx_client.send_signed(
            "/fapi/v3/leverage",
            method="POST",
            parameters={"symbol": symbol, "leverage": str(leverage)},
            limits=self.limits,
        )
        change = LeverageChange.model_validate(data)
        if change.symbol != symbol or change.leverage != leverage:
            raise ValueError("Aster did not confirm the requested symbol and leverage")
        log.info("aster_leverage_set", symbol=symbol, leverage=leverage)
        return change
