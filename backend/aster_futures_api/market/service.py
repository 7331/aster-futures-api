import httpx
import structlog

from aster_futures_api.market.models import (
    AggregateTrade,
    AggregateTradesFromIdQuery,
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
        http_response.raise_for_status()
        server_time_milliseconds: int = http_response.json()["serverTime"]
        logger.info("server_time_fetched")
        return server_time_milliseconds

    async def fetch_exchange_information(self) -> ExchangeInformation:
        http_response = await self.httpx_client.get(url="/fapi/v3/exchangeInfo")
        http_response.raise_for_status()
        exchange_information = ExchangeInformation.model_validate_json(http_response.content)
        logger.info("exchange_information_fetched", symbol_count=len(exchange_information.symbols))
        return exchange_information

    async def fetch_price(self, *, symbol: str) -> PriceTicker:
        http_response = await self.httpx_client.get(url="/fapi/v3/ticker/price", params={"symbol": symbol})
        http_response.raise_for_status()
        price_ticker = PriceTicker.model_validate_json(http_response.content)
        logger.info("price_ticker_fetched", symbol=symbol)
        return price_ticker

    async def fetch_mark_price(self, *, symbol: str) -> MarkPrice:
        http_response = await self.httpx_client.get(url="/fapi/v3/premiumIndex", params={"symbol": symbol})
        http_response.raise_for_status()
        mark_price = MarkPrice.model_validate_json(http_response.content)
        logger.info("mark_price_fetched", symbol=symbol)
        return mark_price

    async def fetch_book_ticker(self, *, symbol: str) -> BookTicker:
        http_response = await self.httpx_client.get(url="/fapi/v3/ticker/bookTicker", params={"symbol": symbol})
        http_response.raise_for_status()
        book_ticker = BookTicker.model_validate_json(http_response.content)
        logger.info("book_ticker_fetched", symbol=symbol)
        return book_ticker

    async def fetch_order_book_depth(self, *, query: OrderBookDepthQuery) -> OrderBook:
        http_response = await self.httpx_client.get(url="/fapi/v3/depth", params=query.model_dump(by_alias=True))
        http_response.raise_for_status()
        order_book = OrderBook.model_validate_json(http_response.content)
        logger.info("order_book_depth_fetched", symbol=query.symbol)
        return order_book

    async def fetch_aggregate_trades(
        self, *, query: AggregateTradesQuery | AggregateTradesFromIdQuery
    ) -> list[AggregateTrade]:
        http_response = await self.httpx_client.get(url="/fapi/v3/aggTrades", params=query.model_dump(by_alias=True))
        http_response.raise_for_status()
        aggregate_trades = [AggregateTrade.model_validate(trade) for trade in http_response.json()]
        logger.info("aggregate_trades_fetched", symbol=query.symbol, count=len(aggregate_trades))
        return aggregate_trades

    async def fetch_funding_rates(self, *, query: FundingRatesQuery) -> list[FundingRate]:
        http_response = await self.httpx_client.get(url="/fapi/v3/fundingRate", params=query.model_dump(by_alias=True))
        http_response.raise_for_status()
        funding_rates = [FundingRate.model_validate(funding_rate) for funding_rate in http_response.json()]
        logger.info("funding_rates_fetched", symbol=query.symbol, count=len(funding_rates))
        return funding_rates

    async def fetch_klines(self, *, query: KlinesQuery) -> list[Kline]:
        http_response = await self.httpx_client.get(url="/fapi/v3/klines", params=query.model_dump(by_alias=True))
        http_response.raise_for_status()
        klines = [
            Kline.model_validate(dict(zip(Kline.model_fields, row, strict=False))) for row in http_response.json()
        ]
        logger.info("klines_fetched", symbol=query.symbol, interval=query.interval, count=len(klines))
        return klines

    async def fetch_mark_price_klines(self, *, query: MarkPriceKlinesQuery) -> list[Kline]:
        http_response = await self.httpx_client.get(
            url="/fapi/v3/markPriceKlines", params=query.model_dump(by_alias=True)
        )
        http_response.raise_for_status()
        klines = [
            Kline.model_validate(dict(zip(Kline.model_fields, row, strict=False))) for row in http_response.json()
        ]
        logger.info("mark_price_klines_fetched", symbol=query.symbol, interval=query.interval, count=len(klines))
        return klines
