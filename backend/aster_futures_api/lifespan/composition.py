from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from math import isfinite
import re

import httpx

from aster_futures_api.configuration import ASTER_FUTURES_URL, ASTER_STREAM_URL, DEFAULT_TIMEOUT_SECONDS
from aster_futures_api.infrastructure.aster_api.account_client import AccountClient
from aster_futures_api.infrastructure.aster_api.authentication import RequestSigner
from aster_futures_api.infrastructure.aster_api.schemas import AsterInputError
from aster_futures_api.infrastructure.aster_api.transport import AsterTransport, RateLimits, SignedQueryTransport
from aster_futures_api.infrastructure.aster_market.client import MarketClient
from aster_futures_api.infrastructure.aster_streams.client import AsterStreams
from aster_futures_api.infrastructure.aster_streams.schemas import StreamEvent
from aster_futures_api.market.service import MarketService
from aster_futures_api.trading.order_service import OrderService
from aster_futures_api.trading.service import AccountService


class AsterServices:
    def __init__(self, *, market: MarketService, client: AccountClient) -> None:
        self.market = market
        self.limits = market.limits
        self.account = AccountService(client=client)
        self.orders = OrderService(client=client)


def parse_base_url(base_url: str) -> httpx.URL:
    try:
        url = httpx.URL(base_url)
    except httpx.InvalidURL:
        raise AsterInputError("Expected a valid Aster base URL") from None
    if not url.is_absolute_url or url.scheme not in {"http", "https"} or url.userinfo or url.query or url.fragment:
        raise AsterInputError("Expected an absolute HTTP base URL without credentials or a query")
    return url


@asynccontextmanager
async def open_aster(
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    base_url: str = ASTER_FUTURES_URL,
    stream_url: str = ASTER_STREAM_URL,
    on_stream_event: Callable[[StreamEvent], None] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    limits: RateLimits | None = None,
) -> AsyncGenerator[MarketService]:
    if not isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise AsterInputError("Expected a positive, finite timeout in seconds")
    url = parse_base_url(base_url)
    transport = SignedQueryTransport(transport=http_transport or httpx.AsyncHTTPTransport())
    async with httpx.AsyncClient(
        base_url=url, timeout=httpx.Timeout(timeout_seconds), transport=transport
    ) as http_client:
        streams = AsterStreams(stream_url=stream_url, on_event=on_stream_event)
        market = MarketService(
            client=MarketClient(transport=AsterTransport(http_client=http_client, limits=limits or RateLimits())),
            streams=streams,
        )
        try:
            yield market
        finally:
            market.listings.close()
            await streams.close()


@asynccontextmanager
async def open_aster_account(
    *,
    signer: RequestSigner,
    user_address: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    base_url: str = ASTER_FUTURES_URL,
    stream_url: str = ASTER_STREAM_URL,
    on_stream_event: Callable[[StreamEvent], None] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    limits: RateLimits | None = None,
) -> AsyncGenerator[AsterServices]:
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", user_address):
        raise AsterInputError("Expected a hexadecimal user address")
    if parse_base_url(base_url).scheme != "https":
        raise AsterInputError("Signed requests require HTTPS")
    async with open_aster(
        timeout_seconds=timeout_seconds,
        base_url=base_url,
        stream_url=stream_url,
        on_stream_event=on_stream_event,
        http_transport=http_transport,
        limits=limits,
    ) as market:
        client = AccountClient(transport=market.client.transport, signer=signer, user_address=user_address)
        services = AsterServices(market=market, client=client)
        try:
            yield services
        finally:
            services.account.close()
