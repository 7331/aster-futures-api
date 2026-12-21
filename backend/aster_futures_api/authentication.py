from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import urlencode

lazy from eth_account import Account

from aster_futures_api.configuration import AsterCredentials


def current_time_microseconds() -> int:
    return round(datetime.now(UTC).timestamp() * 1_000_000)


class AsterAuthentication:
    def __init__(self, *, credentials: AsterCredentials) -> None:
        self.user_address = credentials.user_address
        self.account = Account.from_key(credentials.private_key.get_secret_value())
        if credentials.agent_address and credentials.agent_address.lower() != self.account.address.lower():
            raise ValueError("The signing key does not match the agent address")
        self.last_nonce_microseconds = 0

    def sign_message(self, message: str) -> str:
        signed = self.account.sign_typed_data(
            domain_data={
                "name": "AsterSignTransaction",
                "version": "1",
                "chainId": 1666,
                "verifyingContract": "0x0000000000000000000000000000000000000000",
            },
            message_types={"Message": [{"name": "msg", "type": "string"}]},
            message_data={"msg": message},
        )
        return signed.signature.to_0x_hex()

    def sign_parameters(self, parameters: Mapping[str, str]) -> bytes:
        if "nonce" in parameters:
            nonce_microseconds = int(parameters["nonce"])
            if nonce_microseconds <= self.last_nonce_microseconds:
                raise ValueError("The order nonce must be newer than the previous request")
        else:
            nonce_microseconds = max(current_time_microseconds(), self.last_nonce_microseconds + 1)
        self.last_nonce_microseconds = nonce_microseconds
        fields = {
            **parameters,
            "user": self.user_address,
            "signer": self.account.address,
            "nonce": str(nonce_microseconds),
        }
        message = urlencode(sorted(fields.items()))
        return f"{message}&signature={self.sign_message(message)}".encode("ascii")
