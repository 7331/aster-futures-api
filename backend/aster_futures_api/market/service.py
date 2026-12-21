import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.market.models import (
    AsterAggregateTrade,
    AsterAggregateTradesQuery,
    AsterBookTicker,
    AsterDepthQuery,
    AsterExchangeInformation,
    AsterFundingRate,
    AsterFundingRatesQuery,
    AsterKlinesQuery,
    AsterMarketKline,
    AsterMarkPriceIndex,
    AsterMarkPriceKlinesQuery,
    AsterOrderBookDepth,
    AsterServerTime,
    AsterTickerPrice,
)
from aster_futures_api.models import AsterKline, AsterSymbolQuery

logger = structlog.get_logger(__name__)


class AsterMarketAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_server_time(self) -> AsterServerTime:
        response = await self.httpx_client.get(url="/fapi/v3/time", auth=None)
        response.raise_for_status()
        clock = AsterServerTime.model_validate_json(response.content)
        logger.info("aster_server_time_fetched")
        return clock

    async def fetch_exchange_information(self) -> AsterExchangeInformation:
        response = await self.httpx_client.get(url="/fapi/v3/exchangeInfo", auth=None)
        response.raise_for_status()
        listings = AsterExchangeInformation.model_validate_json(response.content)
        logger.info("aster_exchange_information_fetched", symbols=len(listings.symbols))
        return listings

    async def fetch_price(self, *, symbol: str) -> AsterTickerPrice:
        query = AsterSymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/ticker/price", params=query.to_params(), auth=None)
        response.raise_for_status()
        price = AsterTickerPrice.model_validate_json(response.content, context=query)
        logger.info("aster_price_fetched", symbol=price.symbol)
        return price

    async def fetch_mark(self, *, symbol: str) -> AsterMarkPriceIndex:
        query = AsterSymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/premiumIndex", params=query.to_params(), auth=None)
        response.raise_for_status()
        mark = AsterMarkPriceIndex.model_validate_json(response.content, context=query)
        logger.info("aster_mark_fetched", symbol=mark.symbol)
        return mark

    async def fetch_book(self, *, symbol: str) -> AsterBookTicker:
        query = AsterSymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/ticker/bookTicker", params=query.to_params(), auth=None)
        response.raise_for_status()
        book = AsterBookTicker.model_validate_json(response.content, context=query)
        logger.info("aster_book_fetched", symbol=book.symbol)
        return book

    async def fetch_order_book_depth(self, *, query: AsterDepthQuery) -> AsterOrderBookDepth:
        response = await self.httpx_client.get(url="/fapi/v3/depth", params=query.to_params(), auth=None)
        response.raise_for_status()
        depth = AsterOrderBookDepth.model_validate_json(response.content)
        logger.info("aster_depth_fetched", query=query, bids=len(depth.bids), asks=len(depth.asks))
        return depth

    async def fetch_aggregate_trades(self, *, query: AsterAggregateTradesQuery) -> list[AsterAggregateTrade]:
        response = await self.httpx_client.get(url="/fapi/v3/aggTrades", params=query.to_params(), auth=None)
        response.raise_for_status()
        trades = TypeAdapter(list[AsterAggregateTrade]).validate_json(response.content)
        logger.info("aster_aggregate_trades_fetched", query=query, count=len(trades))
        return trades

    async def fetch_funding_rates(self, *, query: AsterFundingRatesQuery) -> list[AsterFundingRate]:
        response = await self.httpx_client.get(url="/fapi/v3/fundingRate", params=query.to_params(), auth=None)
        response.raise_for_status()
        rates = TypeAdapter(list[AsterFundingRate]).validate_json(response.content, context=query)
        logger.info("aster_funding_rates_fetched", query=query, count=len(rates))
        return rates

    async def fetch_klines(self, *, query: AsterKlinesQuery) -> list[AsterKline]:
        response = await self.httpx_client.get(url="/fapi/v3/klines", params=query.to_params(), auth=None)
        response.raise_for_status()
        candles = TypeAdapter(list[AsterMarketKline]).validate_json(response.content)
        logger.info("aster_klines_fetched", query=query, count=len(candles))
        return candles

    async def fetch_mark_price_klines(self, *, query: AsterMarkPriceKlinesQuery) -> list[AsterKline]:
        response = await self.httpx_client.get(url="/fapi/v3/markPriceKlines", params=query.to_params(), auth=None)
        response.raise_for_status()
        candles = TypeAdapter(list[AsterMarketKline]).validate_json(response.content)
        logger.info("aster_mark_price_klines_fetched", query=query, count=len(candles))
        return candles
