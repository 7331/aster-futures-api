import httpx
from pydantic import TypeAdapter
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
    UserTrade,
    UserTradesQuery,
)
from aster_futures_api.models import OptionalSymbolQuery, SymbolQuery

logger = structlog.get_logger(__name__)


class AccountAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_balances(self) -> list[AssetBalance]:
        http_response = await self.httpx_client.get(url="/fapi/v3/balance")
        http_response.raise_for_status()
        asset_balances = TypeAdapter(list[AssetBalance]).validate_json(http_response.content)
        logger.info("asset_balances_fetched", count=len(asset_balances))
        return asset_balances

    async def fetch_positions(self, *, symbol: str | None = None) -> list[Position]:
        query = OptionalSymbolQuery(symbol=symbol)
        http_response = await self.httpx_client.get(
            url="/fapi/v3/positionRisk", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        positions = TypeAdapter(list[Position]).validate_json(http_response.content)
        logger.info("positions_fetched", symbol=query.symbol, count=len(positions))
        return positions

    async def fetch_commission_rate(self, *, symbol: str) -> CommissionRate:
        query = SymbolQuery(symbol=symbol)
        http_response = await self.httpx_client.get(
            url="/fapi/v3/commissionRate", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        commission_rate = CommissionRate.model_validate_json(http_response.content)
        logger.info("commission_rate_fetched", symbol=query.symbol)
        return commission_rate

    async def fetch_leverage_brackets(self) -> tuple[LeverageBrackets, ...]:
        http_response = await self.httpx_client.get(url="/fapi/v3/leverageBrackets")
        http_response.raise_for_status()
        leverage_brackets = TypeAdapter(tuple[LeverageBrackets, ...]).validate_json(http_response.content)
        logger.info("leverage_brackets_fetched", count=len(leverage_brackets))
        return leverage_brackets

    async def fetch_user_trades(self, *, query: UserTradesQuery) -> list[UserTrade]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/userTrades", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        user_trades = TypeAdapter(list[UserTrade]).validate_json(http_response.content)
        logger.info("user_trades_fetched", symbol=query.symbol, count=len(user_trades))
        return user_trades

    async def set_margin_type(self, *, body: MarginTypeBody) -> MarginTypeChange:
        http_response = await self.httpx_client.post(
            url="/fapi/v3/marginType", data=body.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        margin_type_change = MarginTypeChange.model_validate_json(http_response.content)
        logger.info("margin_type_set", symbol=body.symbol, margin_type=body.margin_type)
        return margin_type_change

    async def set_leverage(self, *, body: LeverageBody) -> LeverageChange:
        http_response = await self.httpx_client.post(
            url="/fapi/v3/leverage", data=body.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        leverage_change = LeverageChange.model_validate_json(http_response.content)
        logger.info("leverage_set", symbol=body.symbol, leverage=body.leverage)
        return leverage_change
