from dataclasses import dataclass, field

lazy from eth_account import Account
lazy from eth_account.messages import SignableMessage, encode_typed_data

ASTER_SIGNING_DOMAIN_NAME = "AsterSignTransaction"
ASTER_SIGNING_DOMAIN_VERSION = "1"
ASTER_SIGNING_CHAIN_ID = 1666
ASTER_SIGNING_VERIFYING_CONTRACT = "0x0000000000000000000000000000000000000000"

TYPED_DATA_TYPES = {
    "EIP712Domain": [
        {"name": "name", "type": "string"},
        {"name": "version", "type": "string"},
        {"name": "chainId", "type": "uint256"},
        {"name": "verifyingContract", "type": "address"},
    ],
    "Message": [{"name": "msg", "type": "string"}],
}


@dataclass(frozen=True, slots=True)
class AsterRequestSigner:
    address: str
    private_key: str = field(repr=False)

    @classmethod
    def from_private_key(cls, private_key: str) -> AsterRequestSigner:
        try:
            account = Account.from_key(private_key)
        except ValueError as error:
            raise ValueError("the private key is not a 32-byte hex string") from error
        return cls(address=account.address, private_key=private_key)

    def sign_message(self, message: str, *, chain_id: int = ASTER_SIGNING_CHAIN_ID) -> str:
        typed_data = {
            "types": TYPED_DATA_TYPES,
            "primaryType": "Message",
            "domain": {
                "name": ASTER_SIGNING_DOMAIN_NAME,
                "version": ASTER_SIGNING_DOMAIN_VERSION,
                "chainId": chain_id,
                "verifyingContract": ASTER_SIGNING_VERIFYING_CONTRACT,
            },
            "message": {"msg": message},
        }
        signable: SignableMessage = encode_typed_data(full_message=typed_data)
        signature_hex = Account.sign_message(signable, private_key=self.private_key).signature.hex()
        return signature_hex if signature_hex.startswith("0x") else f"0x{signature_hex}"
