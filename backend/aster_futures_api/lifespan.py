from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from math import isfinite

import httpx

from aster_futures_api.account.authentication import RequestSigner, SignedClient
from aster_futures_api.responses import RateLimits
from aster_futures_api.service import ASTER_FUTURES_URL, ASTER_STREAM_URL, DEFAULT_TIMEOUT_SECONDS, AsterAPI
from aster_futures_api.streams.models import StreamEvent


@asynccontextmanager
async def open_aster(
    *,
    signer: RequestSigner | None = None,
    user_address: str | None = None,
    base_url: str = ASTER_FUTURES_URL,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    stream_url: str = ASTER_STREAM_URL,
    on_stream_event: Callable[[StreamEvent], None] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    limits: RateLimits | None = None,
) -> AsyncGenerator[AsterAPI]:
    if not isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("Expected a positive, finite timeout in seconds")
    try:
        url = httpx.URL(base_url)
    except httpx.InvalidURL:
        raise ValueError("Expected a valid Aster base URL") from None
    if signer is None and user_address is None:
        client = httpx.AsyncClient(base_url=url, timeout=timeout_seconds, transport=http_transport)
    elif signer is not None and user_address is not None:
        client = SignedClient(
            base_url=url,
            timeout_seconds=timeout_seconds,
            signer=signer,
            user_address=user_address,
            transport=http_transport,
        )
    else:
        raise ValueError("Supply both a signer and user address for signed access")
    async with client:
        api = AsterAPI(httpx_client=client, stream_url=stream_url, on_stream_event=on_stream_event, limits=limits)
        try:
            yield api
        finally:
            await api.streams.close()
