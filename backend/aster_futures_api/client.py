import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import time
from typing import Never
from urllib.parse import urlencode

import httpx
from pydantic import TypeAdapter, ValidationError
import stamina
import structlog
from structlog.contextvars import bound_contextvars

from aster_futures_api.configuration import PUBLIC_READ_ATTEMPTS
from aster_futures_api.schemas import (
    IP_BANNED_HTTP_STATUS,
    MARGIN_TYPE_ALREADY_SET_ERROR_CODE,
    ORDER_DOES_NOT_EXIST_ERROR_CODE,
    RATE_LIMIT_DEFAULT_BACKOFF_SECONDS,
    RATE_LIMIT_ERROR_CODE,
    RATE_LIMITED_HTTP_STATUS,
    SUCCESS_BODY_CODE,
    AggregateTrade,
    AssetBalance,
    AsterApiError,
    AsterMarginSetupNotAppliedError,
    AsterNotExecutedError,
    AsterOrderOutcomeUnknownError,
    AsterOutcomeUnknownError,
    AsterRateLimitedError,
    AsterRequestRejectedError,
    AsterResponseError,
    BookTicker,
    CommissionRate,
    ExchangeInformation,
    ExchangeLabels,
    FundingRate,
    Kline,
    LeverageChange,
    MarginType,
    MarketQuote,
    MarkPriceIndex,
    OpenOrder,
    OrderBookDepth,
    OrderSide,
    OrderType,
    PlacedOrder,
    Position,
    PositionSide,
    SentOrderOutcome,
    SentOrderResolution,
    ServerTime,
    SymbolInformation,
    SymbolLabels,
    SymbolLeverageBrackets,
    SymbolRules,
    TickerPrice,
    TimeInForce,
    UserTrade,
    WorkingType,
    held_quantity_of_positions,
    klines_from_rows,
)
from aster_futures_api.shared_transport import (
    acquire_http_client,
    back_off_host,
    ban_seconds_from_message,
    classified_error,
    clear_host_backoff,
    host_backoff_remaining_seconds,
    host_used_weight_1m,
    next_nonce_microseconds,
    raise_if_backing_off,
    record_used_weight,
    release_http_client,
)
lazy from aster_futures_api.signing import AsterRequestSigner

log = structlog.get_logger()

AGGREGATE_TRADES = TypeAdapter(list[AggregateTrade])
FUNDING_RATES = TypeAdapter(list[FundingRate])
FORM_CONTENT_TYPE = "application/x-www-form-urlencoded"
RETRY_AFTER_HEADER = "Retry-After"
USED_WEIGHT_HEADER = "X-MBX-USED-WEIGHT-1M"
ONE_MINUTE_INTERVAL = "1m"
ONE_HOUR_INTERVAL = "1h"
ORDER_NONCE_WINDOW_MILLISECONDS = 10_000
ORDER_NOT_FOUND_SETTLE_MILLISECONDS = 3_000
NONCE_TOLERANCE_MILLISECONDS = 60_000
ORDER_OUTCOME_RESOLUTION_SECONDS = 90.0
ORDER_OUTCOME_QUERY_PAUSE_SECONDS = 2.0
MARKET_ORDER_FINAL_WAIT_SECONDS = 20.0
EXCHANGE_INFORMATION_REFRESH_SECONDS = 600.0
LEVERAGE_BRACKETS_REFRESH_SECONDS = 600.0
COMMISSION_RATE_REFRESH_SECONDS = 86_400.0
MICROSECONDS_PER_MILLISECOND = 1_000


@dataclass(frozen=True, slots=True)
class SignedRequest:
    query: str
    nonce_microseconds: int


@dataclass(frozen=True, slots=True)
class SentOrder:
    order: PlacedOrder
    sent_at_milliseconds: int


@dataclass(frozen=True, slots=True)
class CachedExchangeInformation:
    fetched_at_monotonic: float
    information: ExchangeInformation


@dataclass(frozen=True, slots=True)
class CachedLeverageBrackets:
    fetched_at_monotonic: float
    brackets: list[SymbolLeverageBrackets]


@dataclass(frozen=True, slots=True)
class CachedCommissionRate:
    fetched_at_monotonic: float
    rate: CommissionRate


exchange_information_cache: dict[str, CachedExchangeInformation] = {}
leverage_brackets_cache: dict[tuple[str, str], CachedLeverageBrackets] = {}
commission_rate_cache: dict[tuple[str, str, str], CachedCommissionRate] = {}


class AsterMarketClient:
    def __init__(self, *, base_url: str, timeout_seconds: float) -> None:
        self._base_url = base_url
        self._host = httpx.URL(base_url).host
        self._timeout_seconds = timeout_seconds
        self._http = acquire_http_client(base_url=base_url, timeout_seconds=timeout_seconds)

    async def close(self) -> None:
        await release_http_client(base_url=self._base_url, timeout_seconds=self._timeout_seconds)

    def backoff_remaining_seconds(self) -> float:
        return host_backoff_remaining_seconds(self._host)

    def used_weight_1m(self) -> int | None:
        return host_used_weight_1m(self._host)

    async def server_time_milliseconds(self) -> int:
        result = await self._public_get("/fapi/v3/time", parameters={}, parse=ServerTime.model_validate)
        return result.server_time_milliseconds

    async def exchange_information(self) -> ExchangeInformation:
        information = await self._public_get(
            "/fapi/v3/exchangeInfo", parameters={}, parse=ExchangeInformation.model_validate
        )
        exchange_information_cache[self._base_url] = CachedExchangeInformation(
            fetched_at_monotonic=time.monotonic(), information=information
        )
        return information

    async def symbol_labels(self) -> list[SymbolLabels]:
        result = await self._public_get("/fapi/v3/exchangeInfo", parameters={}, parse=ExchangeLabels.model_validate)
        return result.symbols

    async def cached_exchange_information(self) -> ExchangeInformation:
        cached = exchange_information_cache.get(self._base_url)
        if cached is None or time.monotonic() - cached.fetched_at_monotonic > EXCHANGE_INFORMATION_REFRESH_SECONDS:
            return await self.exchange_information()
        return cached.information

    async def symbol_information(self, *, symbol: str) -> SymbolInformation:
        listed = _listed_symbol(await self.cached_exchange_information(), symbol=symbol)
        if listed is None:
            listed = _listed_symbol(await self.exchange_information(), symbol=symbol)
        if listed is None:
            raise AsterRequestRejectedError(status_code=None, error_code=None, error_message=f"{symbol} is not listed")
        return listed

    async def symbol_rules(self, *, symbol: str) -> SymbolRules:
        return symbol_rules_from_listing(await self.symbol_information(symbol=symbol))

    async def ticker_price(self, *, symbol: str) -> TickerPrice:
        return await self._get_quote(TickerPrice, path="/fapi/v3/ticker/price", symbol=symbol)

    async def mark_price_index(self, *, symbol: str) -> MarkPriceIndex:
        return await self._get_quote(MarkPriceIndex, path="/fapi/v3/premiumIndex", symbol=symbol)

    async def book_ticker(self, *, symbol: str) -> BookTicker:
        return await self._get_quote(BookTicker, path="/fapi/v3/ticker/bookTicker", symbol=symbol)

    async def _get_quote[Quote: MarketQuote](self, model: type[Quote], *, path: str, symbol: str) -> Quote:
        quote = await self._public_get(path, parameters={"symbol": symbol}, parse=model.model_validate)
        if quote.symbol != symbol:
            raise AsterResponseError(
                status_code=None, error_code=None, error_message=f"expected a quote for {symbol}, got {quote.symbol}"
            )
        return quote

    async def order_book_depth(self, *, symbol: str, limit: int) -> OrderBookDepth:
        return await self._public_get(
            "/fapi/v3/depth", parameters={"symbol": symbol, "limit": str(limit)}, parse=OrderBookDepth.model_validate
        )

    async def aggregate_trades(
        self, *, symbol: str, start_time_milliseconds: int, end_time_milliseconds: int, limit: int
    ) -> list[AggregateTrade]:
        return await self._public_get(
            "/fapi/v3/aggTrades",
            parameters={
                "symbol": symbol,
                "startTime": str(start_time_milliseconds),
                "endTime": str(end_time_milliseconds),
                "limit": str(limit),
            },
            parse=AGGREGATE_TRADES.validate_python,
        )

    async def aggregate_trades_from_id(self, *, symbol: str, aggregate_id: int, limit: int) -> list[AggregateTrade]:
        return await self._public_get(
            "/fapi/v3/aggTrades",
            parameters={"symbol": symbol, "fromId": str(aggregate_id), "limit": str(limit)},
            parse=AGGREGATE_TRADES.validate_python,
        )

    async def funding_rate_history(self, *, symbol: str, start_time_milliseconds: int, limit: int) -> list[FundingRate]:
        return await self._public_get(
            "/fapi/v3/fundingRate",
            parse=FUNDING_RATES.validate_python,
            parameters={"symbol": symbol, "startTime": str(start_time_milliseconds), "limit": str(limit)},
        )

    async def minute_klines(self, *, symbol: str, end_time_milliseconds: int, limit: int) -> list[Kline]:
        return await self._klines(
            symbol=symbol, interval=ONE_MINUTE_INTERVAL, end_time_milliseconds=end_time_milliseconds, limit=limit
        )

    async def hour_klines(self, *, symbol: str, end_time_milliseconds: int, limit: int) -> list[Kline]:
        return await self._klines(
            symbol=symbol, interval=ONE_HOUR_INTERVAL, end_time_milliseconds=end_time_milliseconds, limit=limit
        )

    async def minute_mark_price_klines_from(
        self, *, symbol: str, start_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        return await self._mark_price_klines_from(
            symbol=symbol, interval=ONE_MINUTE_INTERVAL, start_time_milliseconds=start_time_milliseconds, limit=limit
        )

    async def hour_mark_price_klines_from(
        self, *, symbol: str, start_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        return await self._mark_price_klines_from(
            symbol=symbol, interval=ONE_HOUR_INTERVAL, start_time_milliseconds=start_time_milliseconds, limit=limit
        )

    async def _mark_price_klines_from(
        self, *, symbol: str, interval: str, start_time_milliseconds: int, limit: int
    ) -> list[Kline]:
        return await self._public_get(
            "/fapi/v3/markPriceKlines",
            parse=klines_from_rows,
            parameters={
                "symbol": symbol,
                "interval": interval,
                "startTime": str(start_time_milliseconds),
                "limit": str(limit),
            },
        )

    async def _klines(self, *, symbol: str, interval: str, end_time_milliseconds: int, limit: int) -> list[Kline]:
        return await self._public_get(
            "/fapi/v3/klines",
            parse=klines_from_rows,
            parameters={
                "symbol": symbol,
                "interval": interval,
                "endTime": str(end_time_milliseconds),
                "limit": str(limit),
            },
        )

    async def _public_get[Result](
        self, path: str, *, parameters: dict[str, str], parse: Callable[[object], Result]
    ) -> Result:
        async for attempt in stamina.retry_context(
            on=(AsterNotExecutedError, AsterOutcomeUnknownError), attempts=PUBLIC_READ_ATTEMPTS, wait_max=2.0
        ):
            with attempt:
                try:
                    response = await self._send_request(method="GET", url=path, query_parameters=parameters)
                    body = self._checked_body(response)
                except (AsterNotExecutedError, AsterOutcomeUnknownError) as error:
                    log.warning(
                        "aster_read_failed",
                        path=path,
                        attempt=attempt.num,
                        status_code=error.status_code,
                        error_code=error.error_code,
                        error_type=type(error).__name__,
                    )
                    raise
                try:
                    return parse(body)
                except (ValueError, IndexError, InvalidOperation) as error:
                    raise AsterResponseError(
                        status_code=response.status_code,
                        error_code=None,
                        error_message=f"Unexpected response format from {path}",
                    ) from error
        raise AssertionError("Public read ended without a response")

    async def _send_request(
        self,
        *,
        method: str,
        url: str,
        query_parameters: dict[str, str] | None = None,
        form_body: str | None = None,
    ) -> httpx.Response:
        raise_if_backing_off(self._host)
        headers = {"Content-Type": FORM_CONTENT_TYPE} if form_body is not None else None
        try:
            return await self._http.request(method, url, params=query_parameters, content=form_body, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
            raise AsterNotExecutedError(
                status_code=None, error_code=None, error_message=f"not sent: {type(error).__name__}"
            ) from error
        except httpx.HTTPError as error:
            raise AsterOutcomeUnknownError(
                status_code=None, error_code=None, error_message=f"sent, no answer: {type(error).__name__}"
            ) from error

    def _checked_body(self, response: httpx.Response) -> object:
        try:
            body: object = response.json()
        except ValueError:
            body = None
        used_weight_header = response.headers.get(USED_WEIGHT_HEADER)
        if used_weight_header is not None and used_weight_header.strip().isdecimal():
            record_used_weight(self._host, used_weight_1m=int(used_weight_header))
        error_code, error_message = _code_and_message(body)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            if response.is_redirect or response.is_informational:
                raise AsterResponseError(
                    status_code=response.status_code, error_code=None, error_message="Unexpected HTTP status"
                ) from None
            self._raise_api_error(response, error_code=error_code, error_message=error_message)
        if error_code not in {None, SUCCESS_BODY_CODE}:
            self._raise_api_error(response, error_code=error_code, error_message=error_message)
        clear_host_backoff(self._host)
        return body

    def _raise_api_error(self, response: httpx.Response, *, error_code: int | None, error_message: str | None) -> Never:
        stated_wait_seconds = _retry_after_seconds(response)
        error = classified_error(
            status_code=response.status_code,
            error_code=error_code,
            error_message=error_message or response.reason_phrase,
            retry_after_seconds=(
                RATE_LIMIT_DEFAULT_BACKOFF_SECONDS if stated_wait_seconds is None else stated_wait_seconds
            ),
        )
        if isinstance(error, AsterRateLimitedError) and (
            response.status_code in {RATE_LIMITED_HTTP_STATUS, IP_BANNED_HTTP_STATUS}
            or error_code == RATE_LIMIT_ERROR_CODE
        ):
            if stated_wait_seconds is None:
                stated_wait_seconds = ban_seconds_from_message(
                    error.error_message, now_milliseconds=time.time_ns() // 1_000_000
                )
            error.retry_after_seconds = back_off_host(self._host, error=error, stated_wait_seconds=stated_wait_seconds)
        raise error from None


class AsterClient(AsterMarketClient):
    def __init__(
        self,
        *,
        base_url: str,
        signer: AsterRequestSigner,
        user_address: str,
        timeout_seconds: float,
    ) -> None:
        super().__init__(base_url=base_url, timeout_seconds=timeout_seconds)
        self._signer = signer
        self._user_address = user_address

    async def balances(self) -> list[AssetBalance]:
        body = await self._signed_list(method="GET", path="/fapi/v3/balance", parameters={})
        return [AssetBalance.model_validate(item) for item in body]

    async def positions(self, *, symbol: str) -> list[Position]:
        body = await self._signed_list(method="GET", path="/fapi/v3/positionRisk", parameters={"symbol": symbol})
        return [Position.model_validate(item) for item in body]

    async def all_positions(self) -> list[Position]:
        body = await self._signed_list(method="GET", path="/fapi/v3/positionRisk", parameters={})
        return [Position.model_validate(item) for item in body]

    async def held_quantity(self, *, symbol: str, position_side: PositionSide) -> Decimal:
        return held_quantity_of_positions(
            await self.positions(symbol=symbol), symbol=symbol, position_side=position_side
        )

    async def prepare_isolated_leverage(self, *, symbol: str, leverage: int) -> list[Position]:
        await self.set_margin_type(symbol=symbol, margin_type=MarginType.ISOLATED)
        await self.set_leverage(symbol=symbol, leverage=leverage)
        positions = await self.positions(symbol=symbol)
        if any(row.margin_type is not MarginType.ISOLATED or row.leverage != leverage for row in positions):
            raise AsterMarginSetupNotAppliedError(
                status_code=None,
                error_code=None,
                error_message=(
                    f"{symbol} reads "
                    f"{[(row.position_side.value, row.margin_type.value, str(row.leverage)) for row in positions]} "
                    f"after asking for isolated {leverage}x"
                ),
            )
        return positions

    async def commission_rate(self, *, symbol: str) -> CommissionRate:
        body = await self._signed_object(method="GET", path="/fapi/v3/commissionRate", parameters={"symbol": symbol})
        rate = CommissionRate.model_validate(body)
        commission_rate_cache[(self._base_url, self._user_address, symbol)] = CachedCommissionRate(
            fetched_at_monotonic=time.monotonic(), rate=rate
        )
        return rate

    async def cached_commission_rate(self, *, symbol: str) -> CommissionRate:
        cached = commission_rate_cache.get((self._base_url, self._user_address, symbol))
        if cached is not None and time.monotonic() - cached.fetched_at_monotonic < COMMISSION_RATE_REFRESH_SECONDS:
            return cached.rate
        try:
            return await self.commission_rate(symbol=symbol)
        except AsterApiError as error:
            if cached is None:
                raise
            log.warning(
                "commission_rate_refresh_failed_keeping_last",
                symbol=symbol,
                taker_commission_rate=cached.rate.taker_commission_rate,
                error=repr(error),
            )
            return cached.rate

    async def taker_commission_rate(self, *, symbol: str) -> Decimal:
        return (await self.cached_commission_rate(symbol=symbol)).taker_commission_rate

    async def open_orders(self, *, symbol: str) -> list[OpenOrder]:
        body = await self._signed_list(method="GET", path="/fapi/v3/openOrders", parameters={"symbol": symbol})
        return [OpenOrder.model_validate(item) for item in body]

    async def all_open_orders(self) -> list[OpenOrder]:
        body = await self._signed_list(method="GET", path="/fapi/v3/openOrders", parameters={})
        return [OpenOrder.model_validate(item) for item in body]

    async def order(self, *, symbol: str, order_id: int) -> PlacedOrder:
        body = await self._signed_object(
            method="GET",
            path="/fapi/v3/order",
            parameters={"symbol": symbol, "orderId": str(order_id)},
        )
        return PlacedOrder.model_validate(body)

    async def order_by_client_order_id(self, *, symbol: str, client_order_id: str) -> PlacedOrder | None:
        try:
            body = await self._signed_object(
                method="GET",
                path="/fapi/v3/order",
                parameters={"symbol": symbol, "origClientOrderId": client_order_id},
            )
        except AsterRequestRejectedError as error:
            if error.error_code == ORDER_DOES_NOT_EXIST_ERROR_CODE:
                return None
            raise
        return PlacedOrder.model_validate(body)

    async def resolve_sent_order(
        self, *, symbol: str, client_order_id: str, sent_at_milliseconds: int
    ) -> SentOrderResolution:
        found = await self.order_by_client_order_id(symbol=symbol, client_order_id=client_order_id)
        if found is not None and _is_order_sent_since(found, sent_at_milliseconds=sent_at_milliseconds):
            if not found.is_settled:
                return SentOrderResolution(outcome=SentOrderOutcome.UNRESOLVED, order=found)
            outcome = SentOrderOutcome.FILLED if found.executed_quantity > 0 else SentOrderOutcome.NOT_FILLED
            return SentOrderResolution(outcome=outcome, order=found)
        server_milliseconds = await self.server_time_milliseconds()
        final_after_server_milliseconds = (
            sent_at_milliseconds + ORDER_NONCE_WINDOW_MILLISECONDS + ORDER_NOT_FOUND_SETTLE_MILLISECONDS
        )
        if server_milliseconds >= final_after_server_milliseconds:
            return SentOrderResolution(outcome=SentOrderOutcome.NOT_FILLED, order=None)
        return SentOrderResolution(outcome=SentOrderOutcome.UNRESOLVED, order=None)

    async def recent_trades(self, *, symbol: str, limit: int) -> list[UserTrade]:
        body = await self._signed_list(
            method="GET",
            path="/fapi/v3/userTrades",
            parameters={"symbol": symbol, "limit": str(limit)},
        )
        return [UserTrade.model_validate(item) for item in body]

    async def leverage_brackets(self) -> list[SymbolLeverageBrackets]:
        body = await self._signed_list(method="GET", path="/fapi/v3/leverageBrackets", parameters={})
        brackets = [SymbolLeverageBrackets.model_validate(item) for item in body]
        leverage_brackets_cache[(self._base_url, self._user_address)] = CachedLeverageBrackets(
            fetched_at_monotonic=time.monotonic(), brackets=brackets
        )
        return brackets

    async def cached_leverage_brackets(self) -> list[SymbolLeverageBrackets]:
        cached = leverage_brackets_cache.get((self._base_url, self._user_address))
        if cached is None or time.monotonic() - cached.fetched_at_monotonic > LEVERAGE_BRACKETS_REFRESH_SECONDS:
            return await self.leverage_brackets()
        return cached.brackets

    async def trades_since(self, *, symbol: str, start_time_milliseconds: int, limit: int) -> list[UserTrade]:
        body = await self._signed_list(
            method="GET",
            path="/fapi/v3/userTrades",
            parameters={"symbol": symbol, "startTime": str(start_time_milliseconds), "limit": str(limit)},
        )
        return [UserTrade.model_validate(item) for item in body]

    async def set_margin_type(self, *, symbol: str, margin_type: MarginType) -> None:
        try:
            await self._signed_object(
                method="POST",
                path="/fapi/v3/marginType",
                parameters={"symbol": symbol, "marginType": margin_type.value},
            )
        except AsterRequestRejectedError as error:
            if error.error_code != MARGIN_TYPE_ALREADY_SET_ERROR_CODE:
                raise

    async def set_leverage(self, *, symbol: str, leverage: int) -> None:
        body = await self._signed_object(
            method="POST",
            path="/fapi/v3/leverage",
            parameters={"symbol": symbol, "leverage": str(leverage)},
        )
        change = LeverageChange.model_validate(body)
        if change.leverage != leverage:
            raise AsterRequestRejectedError(
                status_code=None,
                error_code=None,
                error_message=f"{symbol} leverage is {change.leverage}, asked for {leverage}",
            )

    async def cancel_order(self, *, symbol: str, order_id: int) -> None:
        await self._signed_object(
            method="DELETE",
            path="/fapi/v3/order",
            parameters={"symbol": symbol, "orderId": str(order_id)},
        )

    async def place_market_order(
        self,
        *,
        symbol: str,
        side: OrderSide,
        position_side: PositionSide,
        quantity: Decimal,
        client_order_id: str,
    ) -> PlacedOrder:
        parameters = {
            "symbol": symbol,
            "side": side.value,
            "positionSide": position_side.value,
            "type": OrderType.MARKET.value,
            "quantity": format(quantity, "f"),
            "newClientOrderId": client_order_id,
            "newOrderRespType": "RESULT",
        }
        sent = await self._send_order(parameters=parameters)
        final = await self._final_market_order(
            symbol=symbol, placed_order=sent.order, sent_at_milliseconds=sent.sent_at_milliseconds
        )
        if final.executed_quantity <= 0:
            log.warning(
                "market_order_rejected_nothing_filled",
                symbol=symbol,
                client_order_id=client_order_id,
                order_status=final.status,
            )
            raise AsterRequestRejectedError(
                status_code=None,
                error_code=None,
                error_message=f"{symbol} market order {client_order_id} ended {final.status} with nothing filled",
            )
        return final

    async def place_limit_order(
        self,
        *,
        symbol: str,
        side: OrderSide,
        position_side: PositionSide,
        quantity: Decimal,
        price: Decimal,
        time_in_force: TimeInForce,
        client_order_id: str,
    ) -> PlacedOrder:
        parameters = {
            "symbol": symbol,
            "side": side.value,
            "positionSide": position_side.value,
            "type": OrderType.LIMIT.value,
            "timeInForce": time_in_force.value,
            "quantity": format(quantity, "f"),
            "price": format(price, "f"),
            "newClientOrderId": client_order_id,
            "newOrderRespType": "RESULT",
        }
        return await self._place_order(parameters=parameters)

    async def place_trailing_stop_order(
        self,
        *,
        symbol: str,
        side: OrderSide,
        position_side: PositionSide,
        quantity: Decimal,
        activation_price: Decimal | None,
        callback_rate_percent: Decimal,
        working_type: WorkingType,
        client_order_id: str,
    ) -> PlacedOrder:
        parameters = {
            "symbol": symbol,
            "side": side.value,
            "positionSide": position_side.value,
            "type": OrderType.TRAILING_STOP_MARKET.value,
            "timeInForce": TimeInForce.GOOD_TILL_CANCEL.value,
            "quantity": format(quantity, "f"),
            "callbackRate": format(callback_rate_percent, "f"),
            "workingType": working_type.value,
            "newClientOrderId": client_order_id,
            "newOrderRespType": "RESULT",
        }
        if activation_price is not None:
            parameters["activationPrice"] = format(activation_price, "f")
        return await self._place_order(parameters=parameters)

    async def _place_order(self, *, parameters: dict[str, str]) -> PlacedOrder:
        return (await self._send_order(parameters=parameters)).order

    async def _send_order(self, *, parameters: dict[str, str]) -> SentOrder:
        symbol = parameters["symbol"]
        client_order_id = parameters["newClientOrderId"]
        signed = self._signed_request({**parameters, "nonceWindow": str(ORDER_NONCE_WINDOW_MILLISECONDS)})
        sent_at_milliseconds = signed.nonce_microseconds // MICROSECONDS_PER_MILLISECOND
        with bound_contextvars(symbol=symbol, client_order_id=client_order_id):
            try:
                body = _object_body(
                    await self._request_body(method="POST", url="/fapi/v3/order", form_body=signed.query)
                )
                return SentOrder(order=PlacedOrder.model_validate(body), sent_at_milliseconds=sent_at_milliseconds)
            except (AsterOutcomeUnknownError, ValidationError) as error:
                log.warning(
                    "order_outcome_unknown_looking_up",
                    symbol=symbol,
                    client_order_id=client_order_id,
                    error=repr(error),
                )
                order = await self._resolve_unknown_order(
                    symbol=symbol,
                    client_order_id=client_order_id,
                    sent_at_milliseconds=sent_at_milliseconds,
                    cause=error,
                )
                return SentOrder(order=order, sent_at_milliseconds=sent_at_milliseconds)

    async def _resolve_unknown_order(
        self, *, symbol: str, client_order_id: str, sent_at_milliseconds: int, cause: Exception
    ) -> PlacedOrder:
        give_up_at_monotonic = time.monotonic() + ORDER_OUTCOME_RESOLUTION_SECONDS
        last_error = cause
        while time.monotonic() < give_up_at_monotonic:
            try:
                resolution = await self.resolve_sent_order(
                    symbol=symbol, client_order_id=client_order_id, sent_at_milliseconds=sent_at_milliseconds
                )
            except (
                AsterOutcomeUnknownError,
                AsterNotExecutedError,
                AsterRateLimitedError,
                AsterResponseError,
            ) as error:
                last_error = error
                log.warning(
                    "order_outcome_lookup_retry",
                    symbol=symbol,
                    client_order_id=client_order_id,
                    retry_in_seconds=ORDER_OUTCOME_QUERY_PAUSE_SECONDS,
                    error=repr(error),
                )
                await asyncio.sleep(ORDER_OUTCOME_QUERY_PAUSE_SECONDS)
                continue
            if resolution.order is not None:
                return resolution.order
            if resolution.outcome is SentOrderOutcome.NOT_FILLED:
                log.warning(
                    "order_not_found_after_nonce_window",
                    symbol=symbol,
                    client_order_id=client_order_id,
                    first_error=repr(cause),
                )
                raise AsterNotExecutedError(
                    status_code=None,
                    error_code=ORDER_DOES_NOT_EXIST_ERROR_CODE,
                    error_message=(
                        f"{symbol} order {client_order_id} not found after its nonceWindow closed "
                        f"(first answer: {cause!r})"
                    ),
                )
            await asyncio.sleep(ORDER_OUTCOME_QUERY_PAUSE_SECONDS)
        log.warning(
            "order_outcome_unknown",
            symbol=symbol,
            client_order_id=client_order_id,
            gave_up_after_seconds=ORDER_OUTCOME_RESOLUTION_SECONDS,
            error=repr(last_error),
        )
        raise AsterOrderOutcomeUnknownError(
            symbol=symbol,
            client_order_id=client_order_id,
            sent_at_milliseconds=sent_at_milliseconds,
            last_error=last_error,
        )

    async def _final_market_order(
        self, *, symbol: str, placed_order: PlacedOrder, sent_at_milliseconds: int
    ) -> PlacedOrder:
        order = placed_order
        give_up_at_monotonic = time.monotonic() + MARKET_ORDER_FINAL_WAIT_SECONDS
        last_error: Exception = AsterOutcomeUnknownError(
            status_code=None, error_code=None, error_message=f"order still {order.status} with no fill price"
        )
        if not order.is_settled:
            log.warning(
                "market_order_waiting_for_fill",
                symbol=symbol,
                client_order_id=placed_order.client_order_id,
                order_status=order.status,
                wait_seconds=MARKET_ORDER_FINAL_WAIT_SECONDS,
            )
        while not order.is_settled:
            if time.monotonic() >= give_up_at_monotonic:
                log.warning(
                    "market_order_outcome_unknown",
                    symbol=symbol,
                    client_order_id=placed_order.client_order_id,
                    order_status=order.status,
                    error=repr(last_error),
                )
                raise AsterOrderOutcomeUnknownError(
                    symbol=symbol,
                    client_order_id=placed_order.client_order_id,
                    sent_at_milliseconds=sent_at_milliseconds,
                    last_error=last_error,
                )
            await asyncio.sleep(ORDER_OUTCOME_QUERY_PAUSE_SECONDS)
            try:
                order = await self.order(symbol=symbol, order_id=placed_order.order_id)
            except AsterApiError as error:
                last_error = error
                log.warning(
                    "market_order_lookup_failed",
                    symbol=symbol,
                    client_order_id=placed_order.client_order_id,
                    error=repr(error),
                )
        return order

    async def _signed_object(self, *, method: str, path: str, parameters: dict[str, str]) -> dict[str, object]:
        return _object_body(await self._send_signed(method=method, path=path, parameters=parameters))

    async def _signed_list(self, *, method: str, path: str, parameters: dict[str, str]) -> list[object]:
        return _list_body(await self._send_signed(method=method, path=path, parameters=parameters))

    async def _request_body(self, *, method: str, url: str, form_body: str | None = None) -> object:
        response = await self._send_request(method=method, url=url, form_body=form_body)
        try:
            return self._checked_body(response)
        except AsterResponseError as error:
            raise AsterOutcomeUnknownError(
                status_code=error.status_code, error_code=error.error_code, error_message=error.error_message
            ) from error

    async def _send_signed(self, *, method: str, path: str, parameters: dict[str, str]) -> object:
        signed = self._signed_request(parameters)
        if method == "GET":
            return await self._request_body(method=method, url=f"{path}?{signed.query}")
        return await self._request_body(method=method, url=path, form_body=signed.query)

    def _signed_request(self, parameters: dict[str, str]) -> SignedRequest:
        nonce = next_nonce_microseconds()
        complete = {**parameters, "user": self._user_address, "signer": self._signer.address, "nonce": str(nonce)}
        message = urlencode(sorted(complete.items()))
        signature = self._signer.sign_message(message)
        return SignedRequest(query=f"{message}&signature={signature}", nonce_microseconds=nonce)


def _object_body(body: object) -> dict[str, object]:
    if not isinstance(body, dict):
        raise AsterOutcomeUnknownError(status_code=None, error_code=None, error_message="expected a JSON object")
    return body


def _list_body(body: object) -> list[object]:
    if not isinstance(body, list):
        raise AsterOutcomeUnknownError(status_code=None, error_code=None, error_message="expected a JSON list")
    return body


def _listed_symbol(information: ExchangeInformation, *, symbol: str) -> SymbolInformation | None:
    return next((item for item in information.symbols if item.symbol == symbol), None)


def _is_order_sent_since(order: PlacedOrder, *, sent_at_milliseconds: int) -> bool:
    if order.order_time_milliseconds is None:
        return True
    return order.order_time_milliseconds >= sent_at_milliseconds - NONCE_TOLERANCE_MILLISECONDS


def _code_and_message(body: object) -> tuple[int | None, str | None]:
    if not isinstance(body, dict) or "code" not in body:
        return None, None
    try:
        error_code = int(str(body["code"]))
    except ValueError:
        return None, None
    message = body.get("msg")
    return error_code, None if message is None else str(message)


def _retry_after_seconds(response: httpx.Response) -> float | None:
    header = response.headers.get(RETRY_AFTER_HEADER)
    if header is None:
        return None
    try:
        return max(0.0, float(header))
    except ValueError:
        return None


def symbol_rules_from_listing(listed: SymbolInformation) -> SymbolRules:
    filters = {symbol_filter.filter_type: symbol_filter for symbol_filter in listed.filters}
    price_filter = filters.get("PRICE_FILTER")
    lot_size_filter = filters.get("LOT_SIZE")
    notional_filter = filters.get("MIN_NOTIONAL")
    percent_price_filter = filters.get("PERCENT_PRICE")
    if (
        price_filter is None
        or price_filter.tick_size is None
        or lot_size_filter is None
        or lot_size_filter.step_size is None
        or lot_size_filter.minimum_quantity is None
        or notional_filter is None
        or notional_filter.minimum_notional is None
        or percent_price_filter is None
        or percent_price_filter.multiplier_up is None
    ):
        raise AsterRequestRejectedError(
            status_code=None, error_code=None, error_message=f"{listed.symbol} has no price or size filter"
        )
    return SymbolRules(
        price_tick_size=price_filter.tick_size,
        quantity_step_size=lot_size_filter.step_size,
        minimum_quantity=lot_size_filter.minimum_quantity,
        minimum_notional=notional_filter.minimum_notional,
        buy_price_multiplier_up=percent_price_filter.multiplier_up,
    )
