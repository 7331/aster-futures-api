from collections.abc import Callable

import httpx

from aster_futures_api.account.authentication import AsterAuthentication, require_credentials
from aster_futures_api.account.service import AsterAccountAPI
from aster_futures_api.market.service import AsterMarketAPI
from aster_futures_api.orders.service import AsterOrdersAPI
from aster_futures_api.streams.models import StreamEvent
from aster_futures_api.streams.service import AsterStreamsAPI

ASTER_FUTURES_URL = "https://fapi.asterdex.com"
ASTER_STREAM_URL = "wss://fstream.asterdex.com/stream?streams="


class AsterAPI:
    def __init__(
        self,
        *,
        httpx_client: httpx.AsyncClient,
        authentication: AsterAuthentication = require_credentials,
        stream_url: str = ASTER_STREAM_URL,
        on_stream_event: Callable[[StreamEvent], None] | None = None,
    ) -> None:
        self.market = AsterMarketAPI(httpx_client=httpx_client)
        self.account = AsterAccountAPI(httpx_client=httpx_client, authentication=authentication)
        self.orders = AsterOrdersAPI(httpx_client=httpx_client, authentication=authentication)
        self.streams = AsterStreamsAPI(stream_url=stream_url, on_event=on_stream_event)
