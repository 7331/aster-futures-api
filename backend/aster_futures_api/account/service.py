import httpx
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

logger = structlog.get_logger(__name__)


class AccountAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_balances(self) -> list[AssetBalance]:
        http_response = await self.httpx_client.get(url="/fapi/v3/balance")
        logger.info("fetch_balances", response=http_response.text)
        http_response.raise_for_status()
        return [AssetBalance.model_validate(asset_balance) for asset_balance in http_response.json()]

    async def fetch_all_positions(self) -> list[Position]:
        http_response = await self.httpx_client.get(url="/fapi/v3/positionRisk")
        logger.info("fetch_all_positions", response=http_response.text)
        http_response.raise_for_status()
        return [Position.model_validate(position) for position in http_response.json()]

    async def fetch_positions(self, *, symbol: str) -> list[Position]:
        http_response = await self.httpx_client.get(url="/fapi/v3/positionRisk", params={"symbol": symbol})
        logger.info("fetch_positions", symbol=symbol, response=http_response.text)
        http_response.raise_for_status()
        return [Position.model_validate(position) for position in http_response.json()]

    async def fetch_commission_rate(self, *, symbol: str) -> CommissionRate:
        http_response = await self.httpx_client.get(url="/fapi/v3/commissionRate", params={"symbol": symbol})
        logger.info("fetch_commission_rate", symbol=symbol, response=http_response.text)
        http_response.raise_for_status()
        return CommissionRate.model_validate_json(http_response.content)

    async def fetch_leverage_brackets(self) -> list[LeverageBrackets]:
        http_response = await self.httpx_client.get(url="/fapi/v3/leverageBrackets")
        logger.info("fetch_leverage_brackets", response=http_response.text)
        http_response.raise_for_status()
        return [LeverageBrackets.model_validate(brackets) for brackets in http_response.json()]

    async def fetch_user_trades(self, *, query: UserTradesQuery) -> list[UserTrade]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/userTrades", params=query.model_dump(by_alias=True, exclude_none=True)
        )
        logger.info("fetch_user_trades", query=query.model_dump(by_alias=True), response=http_response.text)
        http_response.raise_for_status()
        return [UserTrade.model_validate(user_trade) for user_trade in http_response.json()]

    async def set_margin_type(self, *, body: MarginTypeBody) -> MarginTypeChange:
        http_response = await self.httpx_client.post(url="/fapi/v3/marginType", data=body.model_dump(by_alias=True))
        logger.info("set_margin_type", body=body.model_dump(by_alias=True), response=http_response.text)
        http_response.raise_for_status()
        return MarginTypeChange.model_validate_json(http_response.content)

    async def set_leverage(self, *, body: LeverageBody) -> LeverageChange:
        http_response = await self.httpx_client.post(url="/fapi/v3/leverage", data=body.model_dump(by_alias=True))
        logger.info("set_leverage", body=body.model_dump(by_alias=True), response=http_response.text)
        http_response.raise_for_status()
        return LeverageChange.model_validate_json(http_response.content)
