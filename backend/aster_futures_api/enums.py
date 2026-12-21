from enum import IntEnum, StrEnum


class RateLimitKind(StrEnum):
    HOST = "host"
    IP_BAN = "ip_ban"
    ORDERS = "orders"


class ExchangeCode(IntEnum):
    SUCCESS = 200
    UNKNOWN = -1000
    DISCONNECTED = -1001
    RATE_LIMIT = -1003
    UNEXPECTED_RESPONSE = -1006
    BACKEND_TIMEOUT = -1007
    ORDER_RATE_LIMIT = -1015
    ORDER_NOT_FOUND = -2013
    MARGIN_TYPE_ALREADY_SET = -4046
    NONCE_EXPIRED = -4225
    NONCE_WINDOW_PASSED = -4227


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class PositionSide(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"
    BOTH = "BOTH"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_MARKET = "STOP_MARKET"
    TAKE_PROFIT = "TAKE_PROFIT"
    TAKE_PROFIT_MARKET = "TAKE_PROFIT_MARKET"
    TRAILING_STOP_MARKET = "TRAILING_STOP_MARKET"


class OrderStatus(StrEnum):
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"

    @property
    def is_final(self) -> bool:
        return self not in {OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED}


class KlineInterval(StrEnum):
    MINUTE = "1m"
    HOUR = "1h"
