"""One-time pairing codes: only someone looking at the device can link a Telegram chat."""

from __future__ import annotations

import secrets
import time
from typing import Callable


class PairingCodes:
    def __init__(self, ttl_s: float = 600.0, max_attempts: int = 5,
                 clock: Callable[[], float] = time.monotonic, rng=None):
        self.ttl_s = ttl_s
        self.max_attempts = max_attempts
        self._clock = clock
        self._rng = rng or secrets.SystemRandom()
        self._code: str | None = None
        self._opened_at = 0.0
        self._failures = 0

    def open(self) -> str:
        """Create a fresh 6-digit code (valid for ttl_s seconds, max_attempts wrong tries)."""
        self._code = f"{self._rng.randrange(1_000_000):06d}"
        self._opened_at = self._clock()
        self._failures = 0
        return self._code

    def close(self) -> None:
        self._code = None

    @property
    def active(self) -> bool:
        if self._code is None:
            return False
        if self._clock() - self._opened_at >= self.ttl_s or self._failures >= self.max_attempts:
            self.close()
            return False
        return True

    def try_code(self, code: str) -> bool:
        """True exactly once for the right code; wrong tries count towards the limit."""
        if not self.active:
            return False
        # compare bytes: compare_digest rejects non-ASCII str, and strangers can send anything
        if secrets.compare_digest(code.strip().encode("utf-8"), self._code.encode("utf-8")):
            self.close()
            return True
        self._failures += 1
        if self._failures >= self.max_attempts:
            self.close()
        return False
