from collections.abc import Mapping
from importlib.util import find_spec
import re
from threading import Lock
import time
from typing import Literal, Protocol, override
from urllib.parse import urlencode

import httpx
from pydantic import JsonValue, SecretStr
lazy from eth_account import Account
lazy from eth_account.messages import encode_typed_data

from aster_futures_api.account.models import SignedRequest
from aster_futures_api.responses import AsterApiError, AsterUnavailableError, RateLimits, read_response

SIGNED_QUERY = "aster.signed_query"

ASTER_SIGNING_DOMAIN_NAME = "AsterSignTransaction"
ASTER_SIGNING_DOMAIN_VERSION = "1"
ASTER_SIGNING_CHAIN_ID = 1666
ASTER_SIGNING_VERIFYING_CONTRACT = "0x0000000000000000000000000000000000000000"


class RequestSigner(Protocol):
    def sign_request(self, parameters: Mapping[str, str], *, user_address: str) -> SignedRequest: ...


class AsterRequestSigner:
    def __init__(self, *, private_key: SecretStr) -> None:
        if find_spec("eth_account") is None:
            raise RuntimeError("Install aster-futures-api[signing] to sign requests")
        try:
            self._account = Account.from_key(private_key.get_secret_value())
        except ValueError:
            raise ValueError("Expected a 32-byte signing key") from None
        self._last_nonce_microseconds = 0
        self._nonce_lock = Lock()

    @property
    def address(self) -> str:
        return self._account.address

    def sign_request(self, parameters: Mapping[str, str], *, user_address: str) -> SignedRequest:
        with self._nonce_lock:
            nonce = max(time.time_ns() // 1_000, self._last_nonce_microseconds + 1)
            self._last_nonce_microseconds = nonce
        fields = {**parameters, "user": user_address, "signer": self.address, "nonce": str(nonce)}
        message = urlencode(sorted(fields.items()))
        query = SecretStr(f"{message}&signature={self._sign_message(message)}")
        return SignedRequest(query=query, nonce_microseconds=nonce)

    def _sign_message(self, message: str) -> str:
        signable = encode_typed_data(
            domain_data={
                "name": ASTER_SIGNING_DOMAIN_NAME,
                "version": ASTER_SIGNING_DOMAIN_VERSION,
                "chainId": ASTER_SIGNING_CHAIN_ID,
                "verifyingContract": ASTER_SIGNING_VERIFYING_CONTRACT,
            },
            message_types={"Message": [{"name": "msg", "type": "string"}]},
            message_data={"msg": message},
        )
        signature_hex = self._account.sign_message(signable).signature.hex()
        return signature_hex if signature_hex.startswith("0x") else f"0x{signature_hex}"


class _SignedQueryTransport(httpx.AsyncBaseTransport):
    def __init__(self, *, transport: httpx.AsyncBaseTransport) -> None:
        self.transport = transport

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        query: SecretStr | None = request.extensions.pop(SIGNED_QUERY, None)
        if query is None:
            return await self.transport.handle_async_request(request)
        original = request.url
        request.url = original.copy_with(query=query.get_secret_value().encode("ascii"))
        try:
            return await self.transport.handle_async_request(request)
        finally:
            request.url = original

    @override
    async def aclose(self) -> None:
        await self.transport.aclose()


class SignedClient(httpx.AsyncClient):
    def __init__(
        self,
        *,
        base_url: httpx.URL,
        timeout_seconds: float,
        signer: RequestSigner,
        user_address: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", user_address):
            raise ValueError("Expected a hexadecimal user address")
        if base_url.scheme != "https":
            raise ValueError("Signed requests require HTTPS")
        super().__init__(
            base_url=base_url,
            timeout=timeout_seconds,
            transport=_SignedQueryTransport(transport=transport or httpx.AsyncHTTPTransport()),
        )
        self._signer = signer
        self._user_address = user_address
        self._origin = self.base_url

    def sign(self, parameters: Mapping[str, str]) -> SignedRequest:
        return self._signer.sign_request(parameters, user_address=self._user_address)

    async def send_signed(
        self,
        path: str,
        *,
        method: Literal["GET", "POST", "DELETE"],
        parameters: Mapping[str, str] | SignedRequest,
        limits: RateLimits,
    ) -> JsonValue:
        limits.require_capacity()
        if self.base_url != self._origin or not path.startswith("/fapi/v3/"):
            raise ValueError("Expected a V3 endpoint on the configured HTTPS host")
        signed = parameters if isinstance(parameters, SignedRequest) else self.sign(parameters)
        if method == "GET":
            request = self.build_request(method, path, extensions={SIGNED_QUERY: signed.query})
        else:
            request = self.build_request(
                method,
                path,
                content=signed.query.get_secret_value(),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        try:
            response = await self.send(request, follow_redirects=False)
        except httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout:
            raise AsterApiError("The connection failed before Aster received the request") from None
        except httpx.HTTPError:
            raise AsterUnavailableError("The Aster response was lost") from None
        return read_response(response, limits=limits)
