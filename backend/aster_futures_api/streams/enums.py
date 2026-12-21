from enum import StrEnum


class StreamEventKind(StrEnum):
    CONNECTED = "connected"
    RECOVERED = "recovered"
    BAD_MESSAGE = "bad_message"
    STALLED = "stalled"
    RECONNECTING = "reconnecting"
