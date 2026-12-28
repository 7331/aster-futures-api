from enum import StrEnum


class MarginType(StrEnum):
    ISOLATED = "ISOLATED"
    CROSSED = "CROSSED"


class PositionMarginType(StrEnum):
    CROSS = "cross"
    ISOLATED = "isolated"
