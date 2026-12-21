from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

import httpx
from httpx_retries import Retry, RetryTransport

from aster_futures_api.authentication import AsterAuthentication
from aster_futures_api.configuration import AsterAPIConfiguration


def require_credentials(request: httpx.Request) -> httpx.Request:
    raise ValueError(f"Authentication required for {request.url.path}")


def create_authentication(configuration: AsterAPIConfiguration) -> Callable[[httpx.Request], httpx.Request] | None:
    if configuration.credentials is None:
        return None
    origin = httpx.URL(configuration.base_url)
    signer = AsterAuthentication(credentials=configuration.credentials)

    def sign_request(request: httpx.Request) -> httpx.Request:
        if (
            request.url.scheme != "https"
            or request.url.netloc != origin.netloc
            or not request.url.path.startswith("/fapi/v3/")
        ):
            raise ValueError("Expected an Aster V3 request on the configured HTTPS host")
        if request.method == "GET":
            payload = signer.sign_parameters(request.url.params)
            request.extensions["retry"] = Retry(total=0)
            request.extensions["target"] = request.url.copy_with(query=payload).raw_path
            return request
        payload = signer.sign_parameters(httpx.QueryParams(request.content))
        headers = request.headers.copy()
        headers.pop("Content-Length", None)
        return httpx.Request(
            method=request.method, url=request.url, headers=headers, content=payload, extensions=request.extensions
        )

    return sign_request


@asynccontextmanager
async def open_aster_api_httpx_client(
    *,
    configuration: AsterAPIConfiguration,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncGenerator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        base_url=configuration.base_url,
        auth=create_authentication(configuration),
        timeout=httpx.Timeout(configuration.timeout_seconds, connect=min(configuration.timeout_seconds, 5)),
        transport=RetryTransport(
            transport=transport,
            retry=Retry(
                total=3,
                backoff_factor=0.5,
                allowed_methods=["GET"],
                status_forcelist=[code for code in httpx.codes if httpx.codes.is_server_error(code)],
            ),
        ),
    ) as httpx_client:
        yield httpx_client
