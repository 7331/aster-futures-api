import httpx
from pydantic import JsonValue, TypeAdapter
import stamina
import structlog

from aster_futures_api.enums import KlineInterval
from aster_futures_api.market.models import (
    AggregateTrade,
    BookTicker,
    ExchangeInformation,
    FundingRate,
    MarkPriceIndex,
    OrderBookDepth,
    ServerTime,
    TickerPrice,
    parse_klines,
)
from aster_futures_api.models import Kline, normalize_symbol
from aster_futures_api.responses import AsterUnavailableError, RateLimits, read_response

log = structlog.get_logger(__name__)
AGGREGATE_TRADES = TypeAdapter(list[AggregateTrade])
FUNDING_RATES = TypeAdapter(list[FundingRate])


def check_range(*, limit: int, start_time_milliseconds: int = 0, end_time_milliseconds: int | None = None) -> None:
    if limit <= 0 or start_time_milliseconds < 0:
        raise ValueError("Expected a positive limit and a nonnegative start time")
    if end_time_milliseconds is not None and end_time_milliseconds < start_time_milliseconds:
        raise ValueError("Expected a nonnegative, ordered time range")


class AsterMarketAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient, limits: RateLimits) -> None:
        self.httpx_client = httpx_client
        self.limits = limits

    @stamina.retry(on=AsterUnavailableError, attempts=3, wait_max=2.0)
    async def _fetch(self, path: str, *, parameters: dict[str, str | int] | None = None) -> JsonValue:
        self.limits.require_capacity()
        try:
            response = await self.httpx_client.get(path, params=parameters, follow_redirects=False)
        except httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError:
            raise AsterUnavailableError("The Aster response was lost") from None
        return read_response(response, limits=self.limits)

    async def fetch_server_time(self) -> ServerTime:
        clock = ServerTime.model_validate(await self._fetch("/fapi/v3/time"))
        log.debug("aster_server_time_fetched")
        return clock

    async def fetch_exchange_information(self) -> ExchangeInformation:
        directory = ExchangeInformation.model_validate(await self._fetch("/fapi/v3/exchangeInfo"))
        log.debug("aster_exchange_information_fetched", symbols=len(directory.symbols))
        return directory

    async def fetch_price(self, *, symbol: str) -> TickerPrice:
        symbol = normalize_symbol(symbol)
        data = await self._fetch("/fapi/v3/ticker/price", parameters={"symbol": symbol})
        price = TickerPrice.model_validate(data)
        price.require_symbol(symbol=symbol)
        log.debug("aster_price_fetched", symbol=symbol)
        return price

    async def fetch_mark(self, *, symbol: str) -> MarkPriceIndex:
        symbol = normalize_symbol(symbol)
        data = await self._fetch("/fapi/v3/premiumIndex", parameters={"symbol": symbol})
        mark = MarkPriceIndex.model_validate(data)
        mark.require_symbol(symbol=symbol)
        log.debug("aster_mark_fetched", symbol=symbol)
        return mark

    async def fetch_book(self, *, symbol: str) -> BookTicker:
        symbol = normalize_symbol(symbol)
        data = await self._fetch("/fapi/v3/ticker/bookTicker", parameters={"symbol": symbol})
        book = BookTicker.model_validate(data)
        book.require_symbol(symbol=symbol)
        log.debug("aster_book_fetched", symbol=symbol)
        return book

    async def fetch_order_book_depth(self, *, symbol: str, limit: int) -> OrderBookDepth:
        check_range(limit=limit)
        data = await self._fetch("/fapi/v3/depth", parameters={"symbol": normalize_symbol(symbol), "limit": limit})
        depth = OrderBookDepth.model_validate(data)
        log.debug("aster_depth_fetched", symbol=symbol, bids=len(depth.bids), asks=len(depth.asks))
        return depth

    async def fetch_aggregate_trades(
        self, *, symbol: str, start_time_milliseconds: int, end_time_milliseconds: int, limit: int
    ) -> list[AggregateTrade]:
        check_range(
            limit=limit, start_time_milliseconds=start_time_milliseconds, end_time_milliseconds=end_time_milliseconds
        )
        data = await self._fetch(
            "/fapi/v3/aggTrades",
            parameters={
                "symbol": normalize_symbol(symbol),
                "startTime": start_time_milliseconds,
                "endTime": end_time_milliseconds,
                "limit": limit,
            },
        )
        trades = AGGREGATE_TRADES.validate_python(data)
        log.debug("aster_aggregate_trades_fetched", symbol=symbol, count=len(trades))
        return trades

    async def fetch_aggregate_trades_from_id(
        self, *, symbol: str, aggregate_id: int, limit: int
    ) -> list[AggregateTrade]:
        check_range(limit=limit)
        if aggregate_id < 0:
            raise ValueError("Expected a nonnegative aggregate trade ID")
        data = await self._fetch(
            "/fapi/v3/aggTrades",
            parameters={"symbol": normalize_symbol(symbol), "fromId": aggregate_id, "limit": limit},
        )
        trades = AGGREGATE_TRADES.validate_python(data)
        log.debug("aster_aggregate_trades_fetched", symbol=symbol, count=len(trades))
        return trades

    async def fetch_funding_rates(self, *, symbol: str, start_time_milliseconds: int, limit: int) -> list[FundingRate]:
        check_range(limit=limit, start_time_milliseconds=start_time_milliseconds)
        symbol = normalize_symbol(symbol)
        data = await self._fetch(
            "/fapi/v3/fundingRate", parameters={"symbol": symbol, "startTime": start_time_milliseconds, "limit": limit}
        )
        rates = FUNDING_RATES.validate_python(data)
        if any(rate.symbol != symbol for rate in rates):
            raise ValueError("Funding rates belong to another symbol")
        log.debug("aster_funding_rates_fetched", symbol=symbol, count=len(rates))
        return rates

    async def fetch_klines(
        self, *, symbol: str, interval: KlineInterval, end_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        check_range(limit=limit, end_time_milliseconds=end_time_milliseconds)
        data = await self._fetch(
            "/fapi/v3/klines",
            parameters={
                "symbol": normalize_symbol(symbol),
                "interval": interval.value,
                "endTime": end_time_milliseconds,
                "limit": limit,
            },
        )
        klines = parse_klines(data)
        log.debug("aster_klines_fetched", symbol=symbol, count=len(klines))
        return klines

    async def fetch_mark_price_klines(
        self, *, symbol: str, interval: KlineInterval, start_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        check_range(limit=limit, start_time_milliseconds=start_time_milliseconds)
        data = await self._fetch(
            "/fapi/v3/markPriceKlines",
            parameters={
                "symbol": normalize_symbol(symbol),
                "interval": interval.value,
                "startTime": start_time_milliseconds,
                "limit": limit,
            },
        )
        klines = parse_klines(data)
        log.debug("aster_mark_price_klines_fetched", symbol=symbol, count=len(klines))
        return klines
