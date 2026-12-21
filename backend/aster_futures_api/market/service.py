import httpx
from pydantic import PositiveInt, TypeAdapter, validate_call
import structlog

from aster_futures_api.market.models import (
    AggregateTrade,
    AggregateTradesPage,
    AggregateTradesQuery,
    BookTicker,
    DepthQuery,
    ExchangeInformation,
    FundingRate,
    FundingRatesQuery,
    KlinesQuery,
    MarkPrice,
    MarkPriceKlinesQuery,
    OrderBook,
    PriceTicker,
)
from aster_futures_api.models import Kline, Symbol

logger = structlog.get_logger(__name__)


class MarketAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_server_time(self) -> int:
        response = await self.httpx_client.get(url="/fapi/v3/time")
        response.raise_for_status()
        timestamps = TypeAdapter(dict[str, PositiveInt]).validate_json(response.content, strict=True)
        server_time = timestamps["serverTime"]
        logger.info("server_time_fetched")
        return server_time

    async def fetch_exchange_information(self) -> ExchangeInformation:
        response = await self.httpx_client.get(url="/fapi/v3/exchangeInfo")
        response.raise_for_status()
        exchange_information = ExchangeInformation.model_validate_json(response.content)
        logger.info("exchange_information_fetched", symbols=len(exchange_information.symbols))
        return exchange_information

    @validate_call
    async def fetch_price(self, *, symbol: Symbol) -> PriceTicker:
        response = await self.httpx_client.get(url="/fapi/v3/ticker/price", params={"symbol": symbol})
        response.raise_for_status()
        price_ticker = PriceTicker.model_validate_json(response.content)
        logger.info("price_fetched", symbol=symbol)
        return price_ticker

    @validate_call
    async def fetch_mark(self, *, symbol: Symbol) -> MarkPrice:
        response = await self.httpx_client.get(url="/fapi/v3/premiumIndex", params={"symbol": symbol})
        response.raise_for_status()
        mark_price = MarkPrice.model_validate_json(response.content)
        logger.info("mark_fetched", symbol=symbol)
        return mark_price

    @validate_call
    async def fetch_book(self, *, symbol: Symbol) -> BookTicker:
        response = await self.httpx_client.get(url="/fapi/v3/ticker/bookTicker", params={"symbol": symbol})
        response.raise_for_status()
        book_ticker = BookTicker.model_validate_json(response.content)
        logger.info("book_fetched", symbol=symbol)
        return book_ticker

    async def fetch_order_book_depth(self, *, query: DepthQuery) -> OrderBook:
        response = await self.httpx_client.get(url="/fapi/v3/depth", params=query.to_params())
        response.raise_for_status()
        depth = OrderBook.model_validate_json(response.content)
        logger.info("depth_fetched", query=query, bids=len(depth.bids), asks=len(depth.asks))
        return depth

    async def fetch_aggregate_trades(
        self, *, query: AggregateTradesQuery | AggregateTradesPage
    ) -> list[AggregateTrade]:
        response = await self.httpx_client.get(url="/fapi/v3/aggTrades", params=query.to_params())
        response.raise_for_status()
        trades = TypeAdapter(list[AggregateTrade]).validate_json(response.content)
        logger.info("aggregate_trades_fetched", query=query, count=len(trades))
        return trades

    async def fetch_funding_rates(self, *, query: FundingRatesQuery) -> list[FundingRate]:
        response = await self.httpx_client.get(url="/fapi/v3/fundingRate", params=query.to_params())
        response.raise_for_status()
        rates = TypeAdapter(list[FundingRate]).validate_json(response.content)
        logger.info("funding_rates_fetched", query=query, count=len(rates))
        return rates

    async def fetch_klines(self, *, query: KlinesQuery) -> list[Kline]:
        response = await self.httpx_client.get(url="/fapi/v3/klines", params=query.to_params())
        response.raise_for_status()
        candles = TypeAdapter(list[Kline]).validate_json(response.content)
        logger.info("klines_fetched", query=query, count=len(candles))
        return candles

    async def fetch_mark_price_klines(self, *, query: MarkPriceKlinesQuery) -> list[Kline]:
        response = await self.httpx_client.get(url="/fapi/v3/markPriceKlines", params=query.to_params())
        response.raise_for_status()
        candles = TypeAdapter(list[Kline]).validate_json(response.content)
        logger.info("mark_price_klines_fetched", query=query, count=len(candles))
        return candles
