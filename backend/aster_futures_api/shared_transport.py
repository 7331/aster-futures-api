from dataclasses import dataclass
import time

import httpx
import structlog

from aster_futures_api.schemas import (
    ACCOUNT_HALTED_ERROR_CODES,
    BANNED_UNTIL_PATTERN,
    FIRST_SERVER_ERROR_HTTP_STATUS,
    IP_BAN_LONGEST_SECONDS,
    IP_BAN_SHORTEST_SECONDS,
    IP_BANNED_HTTP_STATUS,
    MILLISECONDS_PER_SECOND,
    NOT_EXECUTED_ERROR_CODES,
    OUTCOME_UNKNOWN_ERROR_CODES,
    RATE_LIMIT_ERROR_CODE,
    RATE_LIMITED_ERROR_CODES,
    RATE_LIMITED_HTTP_STATUS,
    AsterAccountHaltedError,
    AsterApiError,
    AsterIpBannedError,
    AsterNotExecutedError,
    AsterOutcomeUnknownError,
    AsterRateLimitedError,
    AsterRequestRejectedError,
)

log = structlog.get_logger()


@dataclass(slots=True)
class SharedConnection:
    http_client: httpx.AsyncClient
    holder_count: int


@dataclass(slots=True)
class HostBackoff:
    blocked_until_monotonic: float = 0.0
    blocking_error: AsterRateLimitedError | None = None
    consecutive_ban_count: int = 0
    used_weight_1m: int | None = None


@dataclass(slots=True)
class NonceClock:
    last_nonce_microseconds: int = 0


shared_connections: dict[tuple[str, float], SharedConnection] = {}
backoff_by_host: dict[str, HostBackoff] = {}
nonce_clock = NonceClock()


def next_nonce_microseconds() -> int:
    now_microseconds = time.time_ns() // 1_000
    nonce_clock.last_nonce_microseconds = max(now_microseconds, nonce_clock.last_nonce_microseconds + 1)
    return nonce_clock.last_nonce_microseconds


def acquire_http_client(*, base_url: str, timeout_seconds: float) -> httpx.AsyncClient:
    key = (base_url, timeout_seconds)
    connection = shared_connections.get(key)
    if connection is None or connection.http_client.is_closed:
        connection = SharedConnection(
            http_client=httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(timeout_seconds)),
            holder_count=0,
        )
        shared_connections[key] = connection
    connection.holder_count += 1
    return connection.http_client


async def release_http_client(*, base_url: str, timeout_seconds: float) -> None:
    key = (base_url, timeout_seconds)
    connection = shared_connections.get(key)
    if connection is None:
        return
    connection.holder_count -= 1
    if connection.holder_count > 0:
        return
    del shared_connections[key]
    await connection.http_client.aclose()


def host_backoff_remaining_seconds(host: str) -> float:
    backoff = backoff_by_host.get(host)
    if backoff is None or backoff.blocking_error is None:
        return 0.0
    return max(0.0, backoff.blocked_until_monotonic - time.monotonic())


def record_used_weight(host: str, *, used_weight_1m: int) -> None:
    backoff_by_host.setdefault(host, HostBackoff()).used_weight_1m = used_weight_1m


def host_used_weight_1m(host: str) -> int | None:
    backoff = backoff_by_host.get(host)
    return None if backoff is None else backoff.used_weight_1m


def raise_if_backing_off(host: str) -> None:
    remaining_seconds = host_backoff_remaining_seconds(host)
    if remaining_seconds <= 0:
        return
    error = backoff_by_host[host].blocking_error
    if error is None:
        return
    error_type = type(error)
    raise error_type(
        status_code=error.status_code,
        error_code=error.error_code,
        error_message=f"not sent, backing off {host} for {remaining_seconds:.0f}s more after: {error.error_message}",
        retry_after_seconds=remaining_seconds,
    )


def back_off_host(host: str, *, error: AsterRateLimitedError, stated_wait_seconds: float | None) -> float:
    backoff = backoff_by_host.setdefault(host, HostBackoff())
    if isinstance(error, AsterIpBannedError):
        doubled_seconds = IP_BAN_SHORTEST_SECONDS * 2**backoff.consecutive_ban_count
        wait_seconds = min(
            doubled_seconds if stated_wait_seconds is None else stated_wait_seconds, IP_BAN_LONGEST_SECONDS
        )
        backoff.consecutive_ban_count += 1
    else:
        wait_seconds = error.retry_after_seconds if stated_wait_seconds is None else stated_wait_seconds
    backoff.blocked_until_monotonic = max(backoff.blocked_until_monotonic, time.monotonic() + wait_seconds)
    backoff.blocking_error = error
    log.warning(
        "aster_host_backing_off",
        host=host,
        wait_seconds=round(wait_seconds, 1),
        stated_wait_seconds=stated_wait_seconds,
        is_ip_ban=isinstance(error, AsterIpBannedError),
        consecutive_ban_count=backoff.consecutive_ban_count,
        status_code=error.status_code,
        error_code=error.error_code,
        error=repr(error),
    )
    return wait_seconds


def clear_host_backoff(host: str) -> None:
    backoff = backoff_by_host.get(host)
    if backoff is None or time.monotonic() < backoff.blocked_until_monotonic:
        return
    backoff.consecutive_ban_count = 0
    backoff.blocking_error = None


def is_ip_ban(*, status_code: int | None, error_code: int | None, error_message: str) -> bool:
    if status_code == IP_BANNED_HTTP_STATUS:
        return True
    return error_code == RATE_LIMIT_ERROR_CODE and BANNED_UNTIL_PATTERN.search(error_message) is not None


def ban_seconds_from_message(error_message: str, *, now_milliseconds: int) -> float | None:
    match = BANNED_UNTIL_PATTERN.search(error_message)
    if match is None:
        return None
    return max(0.0, (int(match.group(1)) - now_milliseconds) / MILLISECONDS_PER_SECOND)


def classified_error(
    *,
    status_code: int | None,
    error_code: int | None,
    error_message: str,
    retry_after_seconds: float,
) -> AsterApiError:
    if is_ip_ban(status_code=status_code, error_code=error_code, error_message=error_message):
        return AsterIpBannedError(
            status_code=status_code,
            error_code=error_code,
            error_message=error_message,
            retry_after_seconds=retry_after_seconds,
        )
    if status_code == RATE_LIMITED_HTTP_STATUS or error_code in RATE_LIMITED_ERROR_CODES:
        return AsterRateLimitedError(
            status_code=status_code,
            error_code=error_code,
            error_message=error_message,
            retry_after_seconds=retry_after_seconds,
        )
    if error_code in OUTCOME_UNKNOWN_ERROR_CODES or (
        status_code is not None and status_code >= FIRST_SERVER_ERROR_HTTP_STATUS
    ):
        return AsterOutcomeUnknownError(status_code=status_code, error_code=error_code, error_message=error_message)
    if error_code in NOT_EXECUTED_ERROR_CODES:
        return AsterNotExecutedError(status_code=status_code, error_code=error_code, error_message=error_message)
    if error_code in ACCOUNT_HALTED_ERROR_CODES:
        return AsterAccountHaltedError(status_code=status_code, error_code=error_code, error_message=error_message)
    return AsterRequestRejectedError(status_code=status_code, error_code=error_code, error_message=error_message)
