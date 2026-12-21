from enum import StrEnum


class AsterTimeInForce(StrEnum):
    GOOD_TILL_CANCEL = "GTC"
    GOOD_TILL_CROSSING = "GTX"
    IMMEDIATE_OR_CANCEL = "IOC"
    FILL_OR_KILL = "FOK"


class AsterWorkingType(StrEnum):
    MARK_PRICE = "MARK_PRICE"
    CONTRACT_PRICE = "CONTRACT_PRICE"
