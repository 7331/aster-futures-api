from enum import StrEnum


class AsterStreamEventKind(StrEnum):
    CONNECTED = "connected"
    RECOVERED = "recovered"
    BAD_MESSAGE = "bad_message"
    STALLED = "stalled"
    RECONNECTING = "reconnecting"
