"""Notice when Telegram is unreachable and when it is back.

Offline/online is judged only from the results of Telegram calls, not from the
Wi-Fi state: the router can be up while the internet is down.
"""

from __future__ import annotations

import functools
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .telegram import TelegramAuthError, TelegramChatError, TelegramConflict, TelegramError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Outage:
    start: float
    end: float


class ConnectionWatch:
    def __init__(self, min_outage_s: float = 120.0, clock: Callable[[], float] = time.time,
                 on_down: Callable[[float], None] | None = None,
                 on_back: Callable[[Outage], None] | None = None,
                 *, monotonic: Callable[[], float] = time.monotonic):
        self._min = min_outage_s
        self._clock = clock
        self._mono = monotonic
        self._on_down = on_down
        self._on_back = on_back
        self._lock = threading.Lock()
        self._mono_start: float | None = None

    def failed(self) -> None:
        with self._lock:
            if self._mono_start is not None:
                return
            self._mono_start = self._mono()
            start = self._clock()
        self._call(self._on_down, start)

    def succeeded(self) -> None:
        # Duration is judged on the monotonic clock: NTP may step the wall clock.
        with self._lock:
            mono_start, self._mono_start = self._mono_start, None
            if mono_start is None:
                return
            duration = self._mono() - mono_start
            now = self._clock()
        if duration >= self._min:
            self._call(self._on_back, Outage(now - duration, now))

    def down_since(self) -> float | None:
        with self._lock:
            if self._mono_start is None:
                return None
            duration = self._mono() - self._mono_start
            if duration >= self._min:
                return self._clock() - duration
            return None

    @staticmethod
    def _call(cb: Callable[[Any], None] | None, arg: Any) -> None:
        if cb is None:
            return
        try:
            cb(arg)
        except Exception:
            log.exception("connection callback failed")


_REACHED = (TelegramAuthError, TelegramChatError, TelegramConflict)


class WatchedClient:
    """Wraps a Telegram client; every call reports reached/unreachable to the watch."""

    def __init__(self, client: Any, watch: ConnectionWatch):
        self._client = client
        self._watch = watch

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr

        @functools.wraps(attr)
        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                result = attr(*args, **kwargs)
            except _REACHED:
                self._watch.succeeded()
                raise
            except TelegramError:
                self._watch.failed()
                raise
            self._watch.succeeded()
            return result

        return call

    def __repr__(self) -> str:
        return repr(self._client)
