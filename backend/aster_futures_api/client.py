from datetime import UTC, datetime
from math import inf
from typing import override
from urllib.parse import urlencode

import httpx
from httpx_retries import Retry, RetryTransport
from pydantic import SecretStr
lazy from eth_account import Account


class Signer:
    def __init__(self, *, user_address: str, private_key: SecretStr) -> None:
        self.user_address = user_address
        self.account = Account.from_key(private_key.get_secret_value())
        self.last_nonce_microseconds = 0

    def next_nonce_microseconds(self) -> int:
        now_microseconds = round(datetime.now(UTC).timestamp() * 1_000_000)
        return max(now_microseconds, self.last_nonce_microseconds + 1)

    def sign(self, request_fields: httpx.QueryParams) -> bytes:
        nonce = int(request_fields["nonce"]) if "nonce" in request_fields else self.next_nonce_microseconds()
        if nonce <= self.last_nonce_microseconds:
            raise ValueError("The order nonce must be newer than the previous request")
        self.last_nonce_microseconds = nonce
        signing_fields = {**request_fields, "user": self.user_address, "signer": self.account.address, "nonce": nonce}
        encoded_message = urlencode(sorted(signing_fields.items()))
        signed_message = self.account.sign_typed_data(
            domain_data={
                "name": "AsterSignTransaction",
                "version": "1",
                "chainId": 1666,
                "verifyingContract": "0x0000000000000000000000000000000000000000",
            },
            message_types={"Message": [{"name": "msg", "type": "string"}]},
            message_data={"msg": encoded_message},
        )
        return f"{encoded_message}&signature={signed_message.signature.to_0x_hex()}".encode("ascii")

    def __call__(self, request: httpx.Request) -> httpx.Request:
        if not str(request.url).startswith("https://fapi.asterdex.com/fapi/v3/"):
            return request
        extensions = request.extensions.copy()
        headers = request.headers.copy()
        if request.method == "GET":
            signed_query = self.sign(request.url.params)
            extensions["target"] = request.url.copy_with(query=signed_query).raw_path
            content = request.content
        else:
            content = self.sign(httpx.QueryParams(request.content))
            headers.pop("Content-Length", None)
        return httpx.Request(
            method=request.method,
            url=request.url,
            headers=headers,
            content=content,
            extensions=extensions,
        )


class SignedTransport(httpx.AsyncBaseTransport):
    """Keep the signed copy inside the transport so HTTPX attaches the original to errors."""

    def __init__(self, *, signer: Signer, transport: httpx.AsyncBaseTransport) -> None:
        self.signer = signer
        self.transport = transport

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.transport.handle_async_request(self.signer(request))

    @override
    async def aclose(self) -> None:
        await self.transport.aclose()


def open_httpx_client(
    *, signer: Signer | None = None, timeout_seconds: float = 15, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    if not 0 < timeout_seconds < inf:
        raise ValueError("The HTTP timeout must be a positive, finite number of seconds")
    if signer is None:
        transport = RetryTransport(
            transport=transport,
            retry=Retry(
                total=3,
                backoff_factor=0.5,
                allowed_methods=["GET"],
                status_forcelist=[code for code in httpx.codes if httpx.codes.is_server_error(code)],
            ),
        )
    else:
        transport = SignedTransport(
            signer=signer, transport=httpx.AsyncHTTPTransport() if transport is None else transport
        )
    return httpx.AsyncClient(
        base_url="https://fapi.asterdex.com",
        timeout=httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5)),
        transport=transport,
    )
