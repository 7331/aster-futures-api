import httpx
from pydantic import PositiveInt, TypeAdapter
import structlog

from aster_futures_api.market.models import (
    AggregateTrade,
    AggregateTradesFromIdQuery,
    AggregateTradesQuery,
    BookTicker,
    ExchangeInformation,
    FundingRate,
    FundingRatesQuery,
    KlinesQuery,
    MarkPrice,
    MarkPriceKlinesQuery,
    OrderBook,
    OrderBookDepthQuery,
    PriceTicker,
)
from aster_futures_api.models import Kline, SymbolQuery

logger = structlog.get_logger(__name__)


class MarketAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.httpx_client = httpx_client

    async def fetch_server_time(self) -> int:
        http_response = await self.httpx_client.get(url="/fapi/v3/time")
        http_response.raise_for_status()
        server_clock = TypeAdapter(dict[str, PositiveInt]).validate_json(http_response.content, strict=True)
        server_time_milliseconds = server_clock["serverTime"]
        logger.info("server_time_fetched")
        return server_time_milliseconds

    async def fetch_exchange_information(self) -> ExchangeInformation:
        http_response = await self.httpx_client.get(url="/fapi/v3/exchangeInfo")
        http_response.raise_for_status()
        exchange_information = ExchangeInformation.model_validate_json(http_response.content)
        logger.info("exchange_information_fetched", symbol_count=len(exchange_information.symbols))
        return exchange_information

    async def fetch_price(self, *, symbol: str) -> PriceTicker:
        query = SymbolQuery(symbol=symbol)
        http_response = await self.httpx_client.get(
            url="/fapi/v3/ticker/price", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        price_ticker = PriceTicker.model_validate_json(http_response.content)
        logger.info("price_ticker_fetched", symbol=query.symbol)
        return price_ticker

    async def fetch_mark_price(self, *, symbol: str) -> MarkPrice:
        query = SymbolQuery(symbol=symbol)
        http_response = await self.httpx_client.get(
            url="/fapi/v3/premiumIndex", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        mark_price = MarkPrice.model_validate_json(http_response.content)
        logger.info("mark_price_fetched", symbol=query.symbol)
        return mark_price

    async def fetch_book_ticker(self, *, symbol: str) -> BookTicker:
        query = SymbolQuery(symbol=symbol)
        http_response = await self.httpx_client.get(
            url="/fapi/v3/ticker/bookTicker", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        book_ticker = BookTicker.model_validate_json(http_response.content)
        logger.info("book_ticker_fetched", symbol=query.symbol)
        return book_ticker

    async def fetch_order_book_depth(self, *, query: OrderBookDepthQuery) -> OrderBook:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/depth", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        order_book = OrderBook.model_validate_json(http_response.content)
        logger.info(
            "order_book_depth_fetched", symbol=query.symbol, bids=len(order_book.bids), asks=len(order_book.asks)
        )
        return order_book

    async def fetch_aggregate_trades(
        self, *, query: AggregateTradesQuery | AggregateTradesFromIdQuery
    ) -> list[AggregateTrade]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/aggTrades", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        aggregate_trades = TypeAdapter(list[AggregateTrade]).validate_json(http_response.content)
        logger.info("aggregate_trades_fetched", symbol=query.symbol, count=len(aggregate_trades))
        return aggregate_trades

    async def fetch_funding_rates(self, *, query: FundingRatesQuery) -> list[FundingRate]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/fundingRate", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        funding_rates = TypeAdapter(list[FundingRate]).validate_json(http_response.content)
        logger.info("funding_rates_fetched", symbol=query.symbol, count=len(funding_rates))
        return funding_rates

    async def fetch_klines(self, *, query: KlinesQuery) -> list[Kline]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/klines", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        klines = TypeAdapter(list[Kline]).validate_json(http_response.content)
        logger.info("klines_fetched", symbol=query.symbol, interval=query.interval, count=len(klines))
        return klines

    async def fetch_mark_price_klines(self, *, query: MarkPriceKlinesQuery) -> list[Kline]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/markPriceKlines", params=query.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        http_response.raise_for_status()
        mark_price_klines = TypeAdapter(list[Kline]).validate_json(http_response.content)
        logger.info(
            "mark_price_klines_fetched", symbol=query.symbol, interval=query.interval, count=len(mark_price_klines)
        )
        return mark_price_klines
