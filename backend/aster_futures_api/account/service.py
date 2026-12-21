import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.account.authentication import AsterAuthentication
from aster_futures_api.account.models import (
    AssetBalance,
    CommissionRate,
    LeverageBody,
    LeverageChange,
    MarginTypeBody,
    MarginTypeChange,
    Position,
    SymbolLeverageBrackets,
    TradesQuery,
    UserTrade,
)
from aster_futures_api.models import AsterResponse, SymbolQuery

logger = structlog.get_logger(__name__)


class AsterAccountAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient, authentication: AsterAuthentication) -> None:
        self.httpx_client = httpx_client
        self.authentication = authentication

    async def fetch_balances(self) -> list[AssetBalance]:
        response = await self.httpx_client.get(url="/fapi/v3/balance", auth=self.authentication)
        response.raise_for_status()
        balances = TypeAdapter(list[AssetBalance], config=AsterResponse.model_config).validate_json(response.content)
        logger.info("aster_balances_fetched", count=len(balances))
        return balances

    async def fetch_positions(self, *, symbol: str | None = None) -> list[Position]:
        query = SymbolQuery(symbol=symbol) if symbol is not None else None
        response = await self.httpx_client.get(
            url="/fapi/v3/positionRisk", params=query.to_params() if query else None, auth=self.authentication
        )
        response.raise_for_status()
        positions = TypeAdapter(list[Position], config=AsterResponse.model_config).validate_json(response.content)
        Position.require_positions(positions, query=query)
        logger.info("aster_positions_fetched", query=query, count=len(positions))
        return positions

    async def fetch_commission_rate(self, *, symbol: str) -> CommissionRate:
        query = SymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(
            url="/fapi/v3/commissionRate", params=query.to_params(), auth=self.authentication
        )
        response.raise_for_status()
        rate = CommissionRate.model_validate_json(response.content)
        rate.require_symbol(symbol=query.symbol)
        logger.info("aster_commission_rate_fetched", symbol=rate.symbol)
        return rate

    async def fetch_leverage_brackets(self) -> tuple[SymbolLeverageBrackets, ...]:
        response = await self.httpx_client.get(url="/fapi/v3/leverageBrackets", auth=self.authentication)
        response.raise_for_status()
        brackets = TypeAdapter(tuple[SymbolLeverageBrackets, ...], config=AsterResponse.model_config).validate_json(
            response.content
        )
        logger.info("aster_leverage_brackets_fetched", count=len(brackets))
        return brackets

    async def fetch_trades(self, *, query: TradesQuery) -> list[UserTrade]:
        response = await self.httpx_client.get(
            url="/fapi/v3/userTrades", params=query.to_params(), auth=self.authentication
        )
        response.raise_for_status()
        trades = TypeAdapter(list[UserTrade], config=AsterResponse.model_config).validate_json(response.content)
        query.require_symbols(trades)
        logger.info("aster_trades_fetched", query=query, count=len(trades))
        return trades

    async def set_margin_type(self, *, body: MarginTypeBody) -> MarginTypeChange:
        response = await self.httpx_client.post(
            url="/fapi/v3/marginType", data=body.to_data(), auth=self.authentication
        )
        response.raise_for_status()
        change = MarginTypeChange.model_validate_json(response.content)
        logger.info("aster_margin_type_set", body=body)
        return change

    async def set_leverage(self, *, body: LeverageBody) -> LeverageChange:
        response = await self.httpx_client.post(url="/fapi/v3/leverage", data=body.to_data(), auth=self.authentication)
        response.raise_for_status()
        change = LeverageChange.model_validate_json(response.content)
        change.require_leverage(body=body)
        logger.info("aster_leverage_set", body=body)
        return change
