import httpx
from pydantic import TypeAdapter, validate_call
import structlog

from aster_futures_api.account.models import (
    AssetBalance,
    CommissionRate,
    LeverageBody,
    LeverageBrackets,
    LeverageChange,
    MarginTypeBody,
    MarginTypeChange,
    Position,
    TradesQuery,
    UserTrade,
)
from aster_futures_api.models import Symbol

logger = structlog.get_logger(__name__)


class AccountAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_balances(self) -> list[AssetBalance]:
        response = await self.httpx_client.get(url="/fapi/v3/balance")
        response.raise_for_status()
        balances = TypeAdapter(list[AssetBalance]).validate_json(response.content)
        logger.info("balances_fetched", count=len(balances))
        return balances

    @validate_call
    async def fetch_positions(self, *, symbol: Symbol | None = None) -> list[Position]:
        params = {"symbol": symbol} if symbol else None
        response = await self.httpx_client.get(url="/fapi/v3/positionRisk", params=params)
        response.raise_for_status()
        positions = TypeAdapter(list[Position]).validate_json(response.content)
        logger.info("positions_fetched", symbol=symbol, count=len(positions))
        return positions

    @validate_call
    async def fetch_commission_rate(self, *, symbol: Symbol) -> CommissionRate:
        response = await self.httpx_client.get(url="/fapi/v3/commissionRate", params={"symbol": symbol})
        response.raise_for_status()
        commission_rate = CommissionRate.model_validate_json(response.content)
        logger.info("commission_rate_fetched", symbol=symbol)
        return commission_rate

    async def fetch_leverage_brackets(self) -> tuple[LeverageBrackets, ...]:
        response = await self.httpx_client.get(url="/fapi/v3/leverageBrackets")
        response.raise_for_status()
        brackets = TypeAdapter(tuple[LeverageBrackets, ...]).validate_json(response.content)
        logger.info("leverage_brackets_fetched", count=len(brackets))
        return brackets

    async def fetch_trades(self, *, query: TradesQuery) -> list[UserTrade]:
        response = await self.httpx_client.get(url="/fapi/v3/userTrades", params=query.to_params())
        response.raise_for_status()
        trades = TypeAdapter(list[UserTrade]).validate_json(response.content)
        logger.info("trades_fetched", query=query, count=len(trades))
        return trades

    async def set_margin_type(self, *, body: MarginTypeBody) -> MarginTypeChange:
        response = await self.httpx_client.post(url="/fapi/v3/marginType", data=body.to_params())
        response.raise_for_status()
        margin_type_change = MarginTypeChange.model_validate_json(response.content)
        logger.info("margin_type_set", body=body)
        return margin_type_change

    async def set_leverage(self, *, body: LeverageBody) -> LeverageChange:
        response = await self.httpx_client.post(url="/fapi/v3/leverage", data=body.to_params())
        response.raise_for_status()
        leverage_change = LeverageChange.model_validate_json(response.content)
        logger.info("leverage_set", body=body)
        return leverage_change
