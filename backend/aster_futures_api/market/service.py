from decimal import Decimal

import httpx
import structlog

from aster_futures_api.market.models import (
    AggregateTrade,
    AggregateTradesFromIDQuery,
    AggregateTradesQuery,
    BookTicker,
    ExchangeInformation,
    FundingRate,
    FundingRatesQuery,
    Kline,
    KlinesQuery,
    MarkPrice,
    MarkPriceKlinesQuery,
    OrderBook,
    OrderBookDepthQuery,
    PriceTicker,
)

logger = structlog.get_logger(__name__)


class MarketAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_server_time(self) -> int:
        http_response = await self.httpx_client.get(url="/fapi/v3/time")
        logger.info("fetch_server_time", response=http_response.text)
        http_response.raise_for_status()
        server_time_milliseconds: int = http_response.json()["serverTime"]
        return server_time_milliseconds

    async def fetch_exchange_information(self) -> ExchangeInformation:
        http_response = await self.httpx_client.get(url="/fapi/v3/exchangeInfo")
        logger.info("fetch_exchange_information", response=http_response.text)
        http_response.raise_for_status()
        return ExchangeInformation.model_validate_json(http_response.content)

    async def fetch_price(self, *, symbol: str) -> PriceTicker:
        http_response = await self.httpx_client.get(url="/fapi/v3/ticker/price", params={"symbol": symbol})
        logger.info("fetch_price", symbol=symbol, response=http_response.text)
        http_response.raise_for_status()
        return PriceTicker.model_validate_json(http_response.content)

    async def fetch_mark_price(self, *, symbol: str) -> MarkPrice:
        http_response = await self.httpx_client.get(url="/fapi/v3/premiumIndex", params={"symbol": symbol})
        logger.info("fetch_mark_price", symbol=symbol, response=http_response.text)
        http_response.raise_for_status()
        return MarkPrice.model_validate_json(http_response.content)

    async def fetch_book_ticker(self, *, symbol: str) -> BookTicker:
        http_response = await self.httpx_client.get(url="/fapi/v3/ticker/bookTicker", params={"symbol": symbol})
        logger.info("fetch_book_ticker", symbol=symbol, response=http_response.text)
        http_response.raise_for_status()
        return BookTicker.model_validate_json(http_response.content)

    async def fetch_remaining_openable_notional(self, *, symbol: str, leverage: int) -> Decimal:
        """Fetch how many USDT all traders together can still open in this contract. -1 means there is no limit."""
        http_response = await self.httpx_client.get(
            url="/fapi/v3/remainingOpenableNotionalValue", params={"symbol": symbol, "leverage": leverage}
        )
        logger.info("fetch_remaining_openable_notional", symbol=symbol, leverage=leverage, response=http_response.text)
        http_response.raise_for_status()
        return Decimal(http_response.json()["remainingOpenableNotionalValue"])

    async def fetch_order_book_depth(self, *, query: OrderBookDepthQuery) -> OrderBook:
        parameters = query.model_dump(by_alias=True)
        http_response = await self.httpx_client.get(url="/fapi/v3/depth", params=parameters)
        logger.info("fetch_order_book_depth", query=parameters, response=http_response.text)
        http_response.raise_for_status()
        return OrderBook.model_validate_json(http_response.content)

    async def fetch_aggregate_trades(
        self, *, query: AggregateTradesQuery | AggregateTradesFromIDQuery
    ) -> list[AggregateTrade]:
        parameters = query.model_dump(by_alias=True)
        http_response = await self.httpx_client.get(url="/fapi/v3/aggTrades", params=parameters)
        logger.info("fetch_aggregate_trades", query=parameters, response=http_response.text)
        http_response.raise_for_status()
        return [AggregateTrade.model_validate(trade) for trade in http_response.json()]

    async def fetch_funding_rates(self, *, query: FundingRatesQuery) -> list[FundingRate]:
        parameters = query.model_dump(by_alias=True)
        http_response = await self.httpx_client.get(url="/fapi/v3/fundingRate", params=parameters)
        logger.info("fetch_funding_rates", query=parameters, response=http_response.text)
        http_response.raise_for_status()
        return [FundingRate.model_validate(funding_rate) for funding_rate in http_response.json()]

    async def fetch_klines(self, *, query: KlinesQuery) -> list[Kline]:
        parameters = query.model_dump(by_alias=True)
        http_response = await self.httpx_client.get(url="/fapi/v3/klines", params=parameters)
        logger.info("fetch_klines", query=parameters, response=http_response.text)
        http_response.raise_for_status()
        return [Kline.model_validate(dict(zip(Kline.model_fields, row, strict=False))) for row in http_response.json()]

    async def fetch_mark_price_klines(self, *, query: MarkPriceKlinesQuery) -> list[Kline]:
        parameters = query.model_dump(by_alias=True)
        http_response = await self.httpx_client.get(url="/fapi/v3/markPriceKlines", params=parameters)
        logger.info("fetch_mark_price_klines", query=parameters, response=http_response.text)
        http_response.raise_for_status()
        return [Kline.model_validate(dict(zip(Kline.model_fields, row, strict=False))) for row in http_response.json()]
