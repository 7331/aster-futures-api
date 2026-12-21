from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx
from httpx_retries import Retry
lazy from eth_account import Account

from aster_futures_api.account.models import AsterCredentials

type AsterAuthentication = Callable[[httpx.Request], httpx.Request]


def require_credentials(request: httpx.Request) -> httpx.Request:
    raise ValueError(f"Authentication required for {request.url.path}")


def create_authentication(*, credentials: AsterCredentials | None, base_url: httpx.URL) -> AsterAuthentication:
    if credentials is None:
        return require_credentials
    account = Account.from_key(credentials.private_key.get_secret_value())
    if credentials.agent_address and credentials.agent_address.lower() != account.address.lower():
        raise ValueError("The signing key does not match the agent address")

    nonce_microseconds = 0

    def sign_request(request: httpx.Request) -> httpx.Request:
        nonlocal nonce_microseconds
        if (
            request.url.scheme != "https"
            or not request.url.path.startswith("/fapi/v3/")
            or request.url.netloc != base_url.netloc
        ):
            raise ValueError("Expected an Aster V3 request on the configured HTTPS host")
        nonce_microseconds = max(round(datetime.now(UTC).timestamp() * 1_000_000), nonce_microseconds + 1)
        parameters = request.url.params if request.method == "GET" else httpx.QueryParams(request.content)
        fields = {
            **parameters,
            "user": credentials.user_address,
            "signer": account.address,
            "nonce": str(nonce_microseconds),
        }
        message = urlencode(sorted(fields.items()))
        signed = account.sign_typed_data(
            domain_data={
                "name": "AsterSignTransaction",
                "version": "1",
                "chainId": 1666,
                "verifyingContract": "0x0000000000000000000000000000000000000000",
            },
            message_types={"Message": [{"name": "msg", "type": "string"}]},
            message_data={"msg": message},
        )
        payload = f"{message}&signature={signed.signature.to_0x_hex()}".encode("ascii")
        if request.method == "GET":
            request.extensions["retry"] = Retry(total=0)
            request.extensions["target"] = request.url.copy_with(query=payload).raw_path
            return request
        request.extensions["sent_at_milliseconds"] = nonce_microseconds // 1_000
        if on_signed := request.extensions.pop("on_signed", None):
            on_signed(nonce_microseconds // 1_000)
        headers = request.headers.copy()
        headers["Content-Length"] = str(len(payload))
        return httpx.Request(
            method=request.method, url=request.url, headers=headers, content=payload, extensions=request.extensions
        )

    return sign_request
