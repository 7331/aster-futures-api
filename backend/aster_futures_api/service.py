import httpx

from aster_futures_api.account.service import AsterAccountAPI
from aster_futures_api.market.service import AsterMarketAPI
from aster_futures_api.orders.service import AsterOrdersAPI


class AsterAPI:
    def __init__(self, *, httpx_client: httpx.AsyncClient) -> None:
        self.market = AsterMarketAPI(httpx_client=httpx_client)
        self.account = AsterAccountAPI(httpx_client=httpx_client)
        self.orders = AsterOrdersAPI(httpx_client=httpx_client)
