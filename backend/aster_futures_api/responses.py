from email.utils import parsedate_to_datetime
import re
import time
from typing import Never, override

import httpx
from pydantic import JsonValue, TypeAdapter
import structlog

from aster_futures_api.enums import ExchangeCode, RateLimitKind

log = structlog.get_logger(__name__)
DEFAULT_BACKOFF_SECONDS = 60.0
MINIMUM_BAN_SECONDS = 120.0
MAXIMUM_BAN_SECONDS = 3 * 24 * 60 * 60.0
WEIGHT_LIFETIME_SECONDS = 60.0
JSON = TypeAdapter(JsonValue)
BANNED_UNTIL = re.compile(r"banned until (\d{13})", re.IGNORECASE)
MAX_HEADER_DIGITS = 12
TRANSIENT_CODES = frozenset(
    {ExchangeCode.UNKNOWN, ExchangeCode.DISCONNECTED, ExchangeCode.UNEXPECTED_RESPONSE, ExchangeCode.BACKEND_TIMEOUT}
)


class AsterApiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None, error_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code

    @override
    def __repr__(self) -> str:
        return f"{type(self).__name__}({str(self)!r}, status_code={self.status_code}, error_code={self.error_code})"


class AsterUnavailableError(AsterApiError):
    pass


class AsterRateLimitedError(AsterApiError):
    def __init__(
        self,
        *,
        kind: RateLimitKind,
        retry_after_seconds: float,
        status_code: int | None,
        error_code: int | None,
    ) -> None:
        super().__init__("Aster rate limit in effect", status_code=status_code, error_code=error_code)
        self.kind = kind
        self.retry_after_seconds = retry_after_seconds


def read_exchange_code(data: JsonValue) -> int | None:
    if not isinstance(data, dict) or "code" not in data:
        return None
    value = data["code"]
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,10}", value):
        return int(value)
    raise ValueError("Invalid exchange code from Aster")


class RateLimits:
    def __init__(self) -> None:
        self.blocked_until = 0.0
        self.order_blocked_until = 0.0
        self.order_status_code: int | None = None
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

    def require_order_capacity(self) -> None:
        self.require_capacity()
        if (remaining := self.order_blocked_until - time.monotonic()) > 0:
            raise AsterRateLimitedError(
                kind=RateLimitKind.ORDERS,
                retry_after_seconds=remaining,
                status_code=self.order_status_code,
                error_code=ExchangeCode.ORDER_RATE_LIMIT,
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
        elif code == ExchangeCode.ORDER_RATE_LIMIT:
            now = time.monotonic()
            deadline = now + (wait if wait is not None else DEFAULT_BACKOFF_SECONDS)
            if deadline >= self.order_blocked_until:
                self.order_blocked_until = deadline
                self.order_status_code = response.status_code
            raise AsterRateLimitedError(
                kind=RateLimitKind.ORDERS,
                retry_after_seconds=self.order_blocked_until - now,
                status_code=self.order_status_code,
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


def read_response(response: httpx.Response, *, limits: RateLimits) -> JsonValue:
    limits.record_weight(response.headers)
    status = response.status_code
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError:
        if response.is_redirect or response.is_informational:
            raise ValueError("Unexpected HTTP status from Aster") from None
    try:
        data = JSON.validate_json(response.content)
        code = read_exchange_code(data)
    except ValueError:
        if response.is_success:
            raise ValueError("Expected a valid Aster JSON response and exchange code") from None
        data = code = None
    if response.is_server_error or status == httpx.codes.REQUEST_TIMEOUT:
        raise AsterUnavailableError("Aster could not confirm the response", status_code=status, error_code=code)
    if status in {httpx.codes.TOO_MANY_REQUESTS, httpx.codes.IM_A_TEAPOT} or code in {
        ExchangeCode.RATE_LIMIT,
        ExchangeCode.ORDER_RATE_LIMIT,
    }:
        message = data.get("msg") if isinstance(data, dict) else None
        limits.raise_limit(response, code=code, message=message if isinstance(message, str) else None)
    if code in TRANSIENT_CODES:
        raise AsterUnavailableError("Aster could not confirm the response", status_code=status, error_code=code)
    if not response.is_success or code not in {None, ExchangeCode.SUCCESS}:
        raise AsterApiError("Aster rejected the request", status_code=status, error_code=code)
    if not limits.remaining_seconds:
        limits.ban_delay_seconds = MINIMUM_BAN_SECONDS
    return data
