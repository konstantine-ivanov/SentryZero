"""Telegram storage warnings: which level the storage has reached, what to say, and telling each level once."""

from __future__ import annotations

import threading

from sentryzero.storage import StorageUse

LEVELS = (80, 90, 95)
GB = 10**9


def storage_level(use: StorageUse, need: int) -> int:
    """100 when the next piece wouldn't fit; else the highest of 80, 90, 95 that the use has reached; else 0."""
    if use.used + need > use.room:
        return 100
    reached = [lv for lv in LEVELS if lv <= use.pct]
    return reached[-1] if reached else 0


def storage_text(use: StorageUse, level: int, per_min: int) -> str:
    room_gb = use.room / GB
    total = f"{room_gb:.1f}" if use.card_limited else f"{use.limit / GB:g}"
    if level >= 100:
        text = f"💾 Storage full ({total} GB) · deleting the oldest clips to make room for new ones."
    else:
        minutes = max(0, use.room - use.used) // per_min if per_min > 0 else 0
        text = (f"💾 Storage {use.pct}% full · {use.used / GB:.1f} of {total} GB used · "
                f"room for about {minutes} min of recording. The oldest clips are deleted once it's full.")
    if use.card_limited:
        text += (f"\nThe memory card is nearly full, so SentryZero can use only {room_gb:.1f} GB "
                 f"instead of {use.limit / GB:g} GB.")
    return text


class StorageGuard:
    """Tells each level once, one message at a time. check() runs on the camera thread, delivered() on the
    notifier's."""

    def __init__(self, told: int = 0):
        self._told = told
        self._in_flight = False
        self._lock = threading.Lock()

    @property
    def told(self) -> int:
        with self._lock:
            return self._told

    def check(self, level: int) -> int | None:
        with self._lock:
            if level == 0:
                self._told = 0
                return None
            if level > self._told and not self._in_flight:
                self._in_flight = True
                return level
            return None

    def delivered(self, level: int, ok: bool) -> None:
        with self._lock:
            self._in_flight = False
            if ok:
                self._told = max(self._told, level)
