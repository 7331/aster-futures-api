from collections.abc import Callable

import httpx

from aster_futures_api.account.authentication import SignedClient
from aster_futures_api.account.service import AsterAccountAPI
from aster_futures_api.market.service import AsterMarketAPI
from aster_futures_api.orders.service import AsterOrdersAPI
from aster_futures_api.responses import RateLimits
from aster_futures_api.streams.models import StreamEvent
from aster_futures_api.streams.service import AsterStreamsAPI

ASTER_FUTURES_URL = "https://fapi.asterdex.com"
ASTER_STREAM_URL = "wss://fstream.asterdex.com/stream?streams="
DEFAULT_TIMEOUT_SECONDS = 15.0


class AsterAPI:
    def __init__(
        self,
        *,
        httpx_client: httpx.AsyncClient,
        stream_url: str = ASTER_STREAM_URL,
        on_stream_event: Callable[[StreamEvent], None] | None = None,
        limits: RateLimits | None = None,
    ) -> None:
        url = httpx_client.base_url
        if not url.is_absolute_url or url.scheme not in {"http", "https"} or url.userinfo or url.query or url.fragment:
            raise ValueError("Expected an absolute HTTP base URL without credentials or a query")
        self.limits = limits or RateLimits()
        self.market = AsterMarketAPI(httpx_client=httpx_client, limits=self.limits)
        self.streams = AsterStreamsAPI(stream_url=stream_url, on_event=on_stream_event)
        self._account: AsterAccountAPI | None = None
        self._orders: AsterOrdersAPI | None = None
        if isinstance(httpx_client, SignedClient):
            self._account = AsterAccountAPI(httpx_client=httpx_client, limits=self.limits)
            self._orders = AsterOrdersAPI(httpx_client=httpx_client, limits=self.limits)

    @property
    def account(self) -> AsterAccountAPI:
        if self._account is None:
            raise ValueError("Account requests require authentication")
        return self._account

    @property
    def orders(self) -> AsterOrdersAPI:
        if self._orders is None:
            raise ValueError("Orders require authentication")
        return self._orders
