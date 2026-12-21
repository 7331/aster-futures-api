from enum import StrEnum


class TimeInForce(StrEnum):
    GOOD_TILL_CANCEL = "GTC"
    GOOD_TILL_CROSSING = "GTX"
    IMMEDIATE_OR_CANCEL = "IOC"
    FILL_OR_KILL = "FOK"


class WorkingType(StrEnum):
    MARK_PRICE = "MARK_PRICE"
    CONTRACT_PRICE = "CONTRACT_PRICE"
