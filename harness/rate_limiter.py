from __future__ import annotations

import asyncio
import time


class TokenBucketRateLimiter:
    """Controls request rate for throughput ramp scenario."""

    def __init__(self, rate: float):
        self.rate = rate
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self.last_time = time.monotonic()
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            if self.interval <= 0:
                return
            now = time.monotonic()
            elapsed = now - self.last_time
            if elapsed < self.interval:
                await asyncio.sleep(self.interval - elapsed)
            self.last_time = time.monotonic()
