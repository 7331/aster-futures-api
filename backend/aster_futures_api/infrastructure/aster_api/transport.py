from collections.abc import Callable
from email.utils import parsedate_to_datetime
import re
import time
from typing import Final, Never, override

import httpx
from pydantic import SecretStr, ValidationError
import stamina
import structlog

from aster_futures_api.configuration import (
    DEFAULT_BACKOFF_SECONDS,
    MAXIMUM_BAN_SECONDS,
    MINIMUM_BAN_SECONDS,
    PUBLIC_READ_ATTEMPTS,
    WEIGHT_LIFETIME_SECONDS,
)
from aster_futures_api.infrastructure.aster_api.schemas import (
    AsterApiError,
    AsterNotExecutedError,
    AsterRateLimitedError,
    AsterRequestRejectedError,
    AsterResponseError,
    AsterUnavailableError,
    ExchangeCode,
    RateLimitKind,
    ResponseCode,
    ServerTime,
)

log = structlog.get_logger(__name__)
BANNED_UNTIL: Final = re.compile(r"banned until (\d{13})", re.IGNORECASE)
MAX_HEADER_DIGITS: Final = 12
SIGNED_QUERY: Final = "aster.signed_query"
TRANSIENT_CODES: Final = frozenset(
    {ExchangeCode.UNKNOWN, ExchangeCode.DISCONNECTED, ExchangeCode.UNEXPECTED_RESPONSE, ExchangeCode.BACKEND_TIMEOUT}
)


class SignedQueryTransport(httpx.AsyncBaseTransport):
    def __init__(self, *, transport: httpx.AsyncBaseTransport) -> None:
        self.transport = transport

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        query: SecretStr | None = request.extensions.pop(SIGNED_QUERY, None)
        if query is None:
            return await self.transport.handle_async_request(request)
        original = request.url
        request.url = original.copy_with(query=query.get_secret_value().encode("ascii"))
        try:
            return await self.transport.handle_async_request(request)
        finally:
            request.url = original

    @override
    async def aclose(self) -> None:
        await self.transport.aclose()


class RateLimits:
    def __init__(self) -> None:
        self.blocked_until = 0.0
        self.kind = RateLimitKind.HOST
        self.status_code: int | None = None
        self.error_code: int | None = None
        self.ban_delay_seconds = MINIMUM_BAN_SECONDS
        self.weight: int | None = None
        self.weight_expires_at = 0.0

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.blocked_until - time.monotonic())

    @property
    def used_weight_last_minute(self) -> int | None:
        return self.weight if time.monotonic() < self.weight_expires_at else None

    def record_weight(self, headers: httpx.Headers) -> None:
        value = headers.get("X-MBX-USED-WEIGHT-1M", "").strip()
        if value.isascii() and value.isdecimal() and len(value) <= MAX_HEADER_DIGITS:
            self.weight = int(value)
            self.weight_expires_at = time.monotonic() + WEIGHT_LIFETIME_SECONDS

    @staticmethod
    def parse_retry_after(header: str | None) -> float | None:
        if not header:
            return None
        value = header.strip()
        if value.isascii() and value.isdecimal() and len(value) <= MAX_HEADER_DIGITS:
            return float(value)
        try:
            moment = parsedate_to_datetime(value)
            if moment.tzinfo is None:
                return None
            return max(0.0, moment.timestamp() - time.time())
        except OverflowError, OSError, TypeError, ValueError:
            return None

    def require_capacity(self) -> None:
        if (remaining := self.remaining_seconds) > 0:
            raise AsterRateLimitedError(
                kind=self.kind, retry_after_seconds=remaining, status_code=self.status_code, error_code=self.error_code
            )

    def raise_limit(self, response: httpx.Response, *, code: int | None, message: str | None) -> Never:
        wait = self.parse_retry_after(response.headers.get("Retry-After"))
        ban = BANNED_UNTIL.search(message or "") if code == ExchangeCode.RATE_LIMIT else None
        if response.status_code == httpx.codes.IM_A_TEAPOT or ban:
            kind = RateLimitKind.IP_BAN
            if ban:
                wait = max(wait or 0, int(ban.group(1)) / 1_000 - time.time())
            if wait is None or wait <= 0:
                wait = self.ban_delay_seconds
            self.ban_delay_seconds = min(self.ban_delay_seconds * 2, MAXIMUM_BAN_SECONDS)
        elif code == ExchangeCode.ORDER_RATE_LIMIT and response.status_code != httpx.codes.TOO_MANY_REQUESTS:
            raise AsterRateLimitedError(
                kind=RateLimitKind.ORDERS,
                retry_after_seconds=wait if wait is not None else DEFAULT_BACKOFF_SECONDS,
                status_code=response.status_code,
                error_code=code,
            )
        else:
            kind = RateLimitKind.HOST
            if wait is None:
                wait = DEFAULT_BACKOFF_SECONDS
        now = time.monotonic()
        extends_block = now + wait >= self.blocked_until
        if (
            now >= self.blocked_until
            or kind is RateLimitKind.IP_BAN
            or (extends_block and self.kind is not RateLimitKind.IP_BAN)
        ):
            self.kind = kind
            self.status_code = response.status_code
            self.error_code = code
        self.blocked_until = max(self.blocked_until, now + wait)
        effective_wait = self.blocked_until - now
        log.warning(
            "aster_rate_limited",
            kind=self.kind,
            retry_after_seconds=effective_wait,
            status_code=self.status_code,
            error_code=self.error_code,
        )
        raise AsterRateLimitedError(
            kind=self.kind, retry_after_seconds=effective_wait, status_code=self.status_code, error_code=self.error_code
        )


class AsterTransport:
    def __init__(self, *, http_client: httpx.AsyncClient, limits: RateLimits) -> None:
        self.http_client = http_client
        self.limits = limits

    async def get_server_time_milliseconds(self) -> int:
        clock = await self.get_public("/fapi/v3/time", parameters={}, parse=ServerTime.model_validate_json)
        return clock.server_time_milliseconds

    async def get_public[Result](
        self,
        path: str,
        *,
        parameters: dict[str, str],
        parse: Callable[[bytes], Result],
    ) -> Result:
        async for attempt in stamina.retry_context(
            on=AsterUnavailableError, attempts=PUBLIC_READ_ATTEMPTS, wait_max=2.0
        ):
            with attempt:
                request = self.http_client.build_request("GET", path, params=parameters)
                try:
                    return await self.send_request(request, parse=parse)
                except AsterUnavailableError as error:
                    log.warning(
                        "aster_public_read_failed",
                        path=path,
                        attempt=attempt.num,
                        status_code=error.status_code,
                        error_code=error.error_code,
                    )
                    raise
        raise RuntimeError("The Aster public read ended without a response")

    async def send_signed[Result](
        self,
        path: str,
        *,
        method: str,
        query: SecretStr,
        parse: Callable[[bytes], Result],
    ) -> Result:
        if method == "GET":
            request = self.http_client.build_request(method, path, extensions={SIGNED_QUERY: query})
        else:
            request = self.http_client.build_request(
                method,
                path,
                content=query.get_secret_value(),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        return await self.send_request(request, parse=parse)

    async def send_request[Result](self, request: httpx.Request, *, parse: Callable[[bytes], Result]) -> Result:
        if self.http_client.is_closed:
            raise AsterApiError("The Aster session has closed")
        self.limits.require_capacity()
        try:
            response = await self.http_client.send(request)
        except httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout:
            if request.method == "GET":
                raise AsterUnavailableError("Could not reach Aster") from None
            raise AsterNotExecutedError("The connection failed before Aster received the request") from None
        except httpx.HTTPError:
            raise AsterUnavailableError("The Aster response was lost") from None
        self.limits.record_weight(response.headers)
        self.check_response(response)
        try:
            result = parse(response.content)
        except ValidationError:
            raise AsterResponseError("Unexpected Aster response", status_code=response.status_code) from None
        if not self.limits.remaining_seconds:
            self.limits.ban_delay_seconds = MINIMUM_BAN_SECONDS
        return result

    @staticmethod
    def read_response_code(response: httpx.Response) -> ResponseCode:
        if not response.content.lstrip().startswith(b"{"):
            return ResponseCode()
        try:
            return ResponseCode.model_validate_json(response.content)
        except ValidationError:
            if response.is_success:
                raise AsterResponseError("Invalid Aster response code", status_code=response.status_code) from None
            return ResponseCode()

    def check_response(self, response: httpx.Response) -> None:
        status = response.status_code
        envelope = self.read_response_code(response)
        code = int(envelope.code) if "code" in envelope.model_fields_set else None
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            if response.is_redirect or response.is_informational:
                raise AsterResponseError("Unexpected HTTP status from Aster", status_code=status) from None
        else:
            if code in {None, ExchangeCode.SUCCESS}:
                return
        if response.is_server_error or status == httpx.codes.REQUEST_TIMEOUT:
            raise AsterUnavailableError("Aster could not confirm the response", status_code=status, error_code=code)
        if status in {httpx.codes.TOO_MANY_REQUESTS, httpx.codes.IM_A_TEAPOT} or code in {
            ExchangeCode.RATE_LIMIT,
            ExchangeCode.ORDER_RATE_LIMIT,
        }:
            self.limits.raise_limit(response, code=code, message=envelope.message)
        if code in TRANSIENT_CODES:
            raise AsterUnavailableError("Aster could not confirm the response", status_code=status, error_code=code)
        if code in {ExchangeCode.NONCE_EXPIRED, ExchangeCode.NONCE_WINDOW_PASSED}:
            raise AsterNotExecutedError("Aster declined the expired request", status_code=status, error_code=code)
        reason = "Unknown Aster futures symbol" if code == ExchangeCode.INVALID_SYMBOL else "Aster rejected the request"
        raise AsterRequestRejectedError(reason, status_code=status, error_code=code)
