import httpx
from pydantic import TypeAdapter
import structlog

from aster_futures_api.market.models import (
    AggregateTrade,
    AggregateTradesQuery,
    BookTicker,
    DepthQuery,
    ExchangeInformation,
    FundingRate,
    FundingRatesQuery,
    KlinesQuery,
    MarketKline,
    MarkPriceIndex,
    MarkPriceKlinesQuery,
    OrderBookDepth,
    ServerTime,
    TickerPrice,
)
from aster_futures_api.models import Kline, SymbolQuery

logger = structlog.get_logger(__name__)


class AsterMarketAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_server_time(self) -> ServerTime:
        response = await self.httpx_client.get(url="/fapi/v3/time")
        response.raise_for_status()
        clock = ServerTime.model_validate_json(response.content)
        logger.info("aster_server_time_fetched")
        return clock

    async def fetch_exchange_information(self) -> ExchangeInformation:
        response = await self.httpx_client.get(url="/fapi/v3/exchangeInfo")
        response.raise_for_status()
        listings = ExchangeInformation.model_validate_json(response.content)
        logger.info("aster_exchange_information_fetched", symbols=len(listings.symbols))
        return listings

    async def fetch_price(self, *, symbol: str) -> TickerPrice:
        query = SymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/ticker/price", params=query.to_params())
        response.raise_for_status()
        price = TickerPrice.model_validate_json(response.content)
        price.require_symbol(symbol=query.symbol)
        logger.info("aster_price_fetched", symbol=price.symbol)
        return price

    async def fetch_mark(self, *, symbol: str) -> MarkPriceIndex:
        query = SymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/premiumIndex", params=query.to_params())
        response.raise_for_status()
        mark = MarkPriceIndex.model_validate_json(response.content)
        mark.require_symbol(symbol=query.symbol)
        logger.info("aster_mark_fetched", symbol=mark.symbol)
        return mark

    async def fetch_book(self, *, symbol: str) -> BookTicker:
        query = SymbolQuery(symbol=symbol)
        response = await self.httpx_client.get(url="/fapi/v3/ticker/bookTicker", params=query.to_params())
        response.raise_for_status()
        book = BookTicker.model_validate_json(response.content)
        book.require_symbol(symbol=query.symbol)
        logger.info("aster_book_fetched", symbol=book.symbol)
        return book

    async def fetch_order_book_depth(self, *, query: DepthQuery) -> OrderBookDepth:
        response = await self.httpx_client.get(url="/fapi/v3/depth", params=query.to_params())
        response.raise_for_status()
        depth = OrderBookDepth.model_validate_json(response.content)
        logger.info("aster_depth_fetched", query=query, bids=len(depth.bids), asks=len(depth.asks))
        return depth

    async def fetch_aggregate_trades(self, *, query: AggregateTradesQuery) -> list[AggregateTrade]:
        response = await self.httpx_client.get(url="/fapi/v3/aggTrades", params=query.to_params())
        response.raise_for_status()
        trades = TypeAdapter(list[AggregateTrade]).validate_json(response.content)
        logger.info("aster_aggregate_trades_fetched", query=query, count=len(trades))
        return trades

    async def fetch_funding_rates(self, *, query: FundingRatesQuery) -> list[FundingRate]:
        response = await self.httpx_client.get(url="/fapi/v3/fundingRate", params=query.to_params())
        response.raise_for_status()
        rates = TypeAdapter(list[FundingRate]).validate_json(response.content)
        query.require_symbols(rates)
        logger.info("aster_funding_rates_fetched", query=query, count=len(rates))
        return rates

    async def fetch_klines(self, *, query: KlinesQuery) -> list[Kline]:
        response = await self.httpx_client.get(url="/fapi/v3/klines", params=query.to_params())
        response.raise_for_status()
        candles = TypeAdapter(list[MarketKline]).validate_json(response.content)
        logger.info("aster_klines_fetched", query=query, count=len(candles))
        return candles

    async def fetch_mark_price_klines(self, *, query: MarkPriceKlinesQuery) -> list[Kline]:
        response = await self.httpx_client.get(url="/fapi/v3/markPriceKlines", params=query.to_params())
        response.raise_for_status()
        candles = TypeAdapter(list[MarketKline]).validate_json(response.content)
        logger.info("aster_mark_price_klines_fetched", query=query, count=len(candles))
        return candles
