from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing, asynccontextmanager
from math import isfinite

import httpx
from httpx_retries import Retry, RetryTransport

from aster_futures_api.account.authentication import create_authentication
from aster_futures_api.account.models import AsterCredentials
from aster_futures_api.service import ASTER_FUTURES_URL, ASTER_STREAM_URL, AsterAPI
from aster_futures_api.streams.models import StreamEvent


@asynccontextmanager
async def open_aster(
    *,
    credentials: AsterCredentials | None = None,
    base_url: str = ASTER_FUTURES_URL,
    timeout_seconds: float = 15,
    stream_url: str = ASTER_STREAM_URL,
    on_stream_event: Callable[[StreamEvent], None] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncGenerator[AsterAPI]:
    url = httpx.URL(base_url)
    if not url.is_absolute_url or url.scheme not in {"https", "http"} or url.userinfo or url.query or url.fragment:
        raise ValueError("Expected an HTTP base URL without credentials, a query or a fragment")
    if credentials and url.scheme != "https":
        raise ValueError("Signed requests require HTTPS")
    if not isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("Expected a positive, finite timeout in seconds")
    authentication = create_authentication(credentials=credentials, base_url=url)
    async with httpx.AsyncClient(
        base_url=url,
        timeout=httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5)),
        transport=RetryTransport(
            transport=http_transport,
            retry=Retry(total=2, backoff_factor=0.5, allowed_methods=["GET"], status_forcelist=range(500, 600)),
        ),
    ) as httpx_client:
        api = AsterAPI(
            httpx_client=httpx_client,
            authentication=authentication,
            stream_url=stream_url,
            on_stream_event=on_stream_event,
        )
        async with aclosing(api.streams):
            yield api
