from collections.abc import Mapping
from importlib.util import find_spec
from threading import Lock
import time
from typing import Final, Protocol
from urllib.parse import urlencode

from pydantic import SecretStr
lazy from eth_account import Account
lazy from eth_account.messages import encode_typed_data

from aster_futures_api.infrastructure.aster_api.schemas import AsterInputError, SignedRequest

ASTER_SIGNING_DOMAIN_NAME: Final = "AsterSignTransaction"
ASTER_SIGNING_DOMAIN_VERSION: Final = "1"
ASTER_SIGNING_CHAIN_ID: Final = 1666
ASTER_SIGNING_VERIFYING_CONTRACT: Final = "0x0000000000000000000000000000000000000000"


class RequestSigner(Protocol):
    def sign_request(self, parameters: Mapping[str, str], *, user_address: str) -> SignedRequest: ...


class AsterRequestSigner:
    def __init__(self, *, private_key: SecretStr) -> None:
        if find_spec("eth_account") is None:
            raise RuntimeError("Install aster-futures-api[signing] to sign requests")
        try:
            self.account = Account.from_key(private_key.get_secret_value())
        except ValueError:
            raise AsterInputError("Expected a 32-byte signing key") from None
        self.last_nonce_microseconds = 0
        self.nonce_lock = Lock()

    @property
    def address(self) -> str:
        return self.account.address

    def sign_request(self, parameters: Mapping[str, str], *, user_address: str) -> SignedRequest:
        with self.nonce_lock:
            nonce = max(time.time_ns() // 1_000, self.last_nonce_microseconds + 1)
            self.last_nonce_microseconds = nonce
        fields = {**parameters, "user": user_address, "signer": self.address, "nonce": str(nonce)}
        message = urlencode(sorted(fields.items()))
        query = SecretStr(f"{message}&signature={self.sign_message(message)}")
        return SignedRequest(query=query, nonce_microseconds=nonce)

    def sign_message(self, message: str) -> str:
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
        signature_hex = self.account.sign_message(signable).signature.hex()
        return signature_hex if signature_hex.startswith("0x") else f"0x{signature_hex}"
