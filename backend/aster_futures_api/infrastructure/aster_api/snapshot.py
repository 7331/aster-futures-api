import asyncio
from collections.abc import Awaitable, Callable
import time

from aster_futures_api.infrastructure.aster_api.schemas import AsterApiError


class Snapshot[Value]:
    def __init__(self, *, load: Callable[[], Awaitable[Value]], lifetime_seconds: float) -> None:
        self.load = load
        self.lifetime_seconds = lifetime_seconds
        self.lock = asyncio.Lock()
        self.value: Value | None = None
        self.expires_at = 0.0
        self.closed = False

    async def get_value(self) -> Value:
        async with self.lock:
            if self.closed:
                raise AsterApiError("The Aster session has closed")
            if self.value is None or time.monotonic() >= self.expires_at:
                value = await self.load()
                if self.closed:
                    raise AsterApiError("The Aster session closed during refresh")
                self.value = value
                self.expires_at = time.monotonic() + self.lifetime_seconds
            return self.value

    def invalidate(self) -> None:
        self.value = None
        self.expires_at = 0.0

    def close(self) -> None:
        self.closed = True
        self.invalidate()
