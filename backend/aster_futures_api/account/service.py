import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.account.models import (
    AsterAssetBalance,
    AsterCommissionRate,
    AsterLeverageBody,
    AsterLeverageChange,
    AsterMarginTypeBody,
    AsterMarginTypeChange,
    AsterPosition,
    AsterSymbolLeverageBrackets,
    AsterTradesQuery,
    AsterUserTrade,
)
from aster_futures_api.client import require_credentials
from aster_futures_api.models import AsterResponse, AsterSymbolQuery

logger = structlog.get_logger(__name__)


class AsterAccountAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client
        self.authentication = httpx_client.auth or require_credentials

    async def fetch_balances(self) -> list[AsterAssetBalance]:
        response = await self.httpx_client.get(url="/fapi/v3/balance", auth=self.authentication)
        response.raise_for_status()
        balances = TypeAdapter(list[AsterAssetBalance], config=AsterResponse.model_config).validate_json(
            response.content
        )
        logger.info("aster_balances_fetched", count=len(balances))
        return balances

    async def fetch_positions(self, *, symbol: str | None = None) -> list[AsterPosition]:
        query = AsterSymbolQuery(symbol=symbol) if symbol is not None else None
        response = await self.httpx_client.get(
            url="/fapi/v3/positionRisk", params=query.to_params() if query else None, auth=self.authentication
        )
        response.raise_for_status()
        positions = TypeAdapter(list[AsterPosition], config=AsterResponse.model_config).validate_json(
            response.content, context=query
        )
        logger.info("aster_positions_fetched", query=query, count=len(positions))
        return positions

    async def fetch_commission_rate(self, *, symbol: str) -> AsterCommissionRate:
        query = AsterSymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(
            url="/fapi/v3/commissionRate", params=query.to_params(), auth=self.authentication
        )
        response.raise_for_status()
        rate = AsterCommissionRate.model_validate_json(response.content, context=query)
        logger.info("aster_commission_rate_fetched", symbol=rate.symbol)
        return rate

    async def fetch_leverage_brackets(self) -> tuple[AsterSymbolLeverageBrackets, ...]:
        response = await self.httpx_client.get(url="/fapi/v3/leverageBrackets", auth=self.authentication)
        response.raise_for_status()
        brackets = TypeAdapter(
            tuple[AsterSymbolLeverageBrackets, ...], config=AsterResponse.model_config
        ).validate_json(response.content)
        logger.info("aster_leverage_brackets_fetched", count=len(brackets))
        return brackets

    async def fetch_trades(self, *, query: AsterTradesQuery) -> list[AsterUserTrade]:
        response = await self.httpx_client.get(
            url="/fapi/v3/userTrades", params=query.to_params(), auth=self.authentication
        )
        response.raise_for_status()
        trades = TypeAdapter(list[AsterUserTrade], config=AsterResponse.model_config).validate_json(
            response.content, context=query
        )
        logger.info("aster_trades_fetched", query=query, count=len(trades))
        return trades

    async def set_margin_type(self, *, body: AsterMarginTypeBody) -> AsterMarginTypeChange:
        response = await self.httpx_client.post(
            url="/fapi/v3/marginType", data=body.to_data(), auth=self.authentication
        )
        response.raise_for_status()
        change = AsterMarginTypeChange.model_validate_json(response.content)
        logger.info("aster_margin_type_set", body=body)
        return change

    async def set_leverage(self, *, body: AsterLeverageBody) -> AsterLeverageChange:
        response = await self.httpx_client.post(url="/fapi/v3/leverage", data=body.to_data(), auth=self.authentication)
        response.raise_for_status()
        change = AsterLeverageChange.model_validate_json(response.content, context=body)
        logger.info("aster_leverage_set", body=body)
        return change
