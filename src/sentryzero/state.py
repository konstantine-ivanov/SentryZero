"""Private app state that the app itself writes: bot token, paired chats, armed on/off.

Kept separate from the settings file (which the user edits) and saved with
owner-only permissions, because the bot token is a secret.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    """One lock per resolved path, shared by every StateStore that points at the same file."""
    key = str(path.resolve())
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


class StateError(RuntimeError):
    """The state file exists but can't be read. We refuse to overwrite it silently."""


@dataclass
class State:
    bot_token: str | None = None
    chat_ids: list[int] = field(default_factory=list)
    armed: bool = True
    camera_alerted: bool = False  # the owner was told the camera is busy; don't repeat it on every start
    muted_until: float | None = None  # Unix time; person alerts are held back until then
    alive_at: float | None = None  # Unix time; None = no CCTV session is marked as running
    news: list[str] = field(default_factory=list)  # lines to tell the owner when Telegram is reachable
    status_messages: dict[int, int] = field(default_factory=dict)  # chat id -> pinned message id
    storage_told: int = 0  # the highest storage level (80, 90, 95, 100) the owner was told; 0 = none


def _opt_float(value) -> float | None:
    return None if value is None else float(value)


class StateStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = _lock_for(self.path)

    def load(self) -> State:
        if not self.path.exists():
            return State()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            news = data.get("news", [])
            if not isinstance(news, list) or not all(isinstance(n, str) for n in news):
                raise TypeError("news must be a list of strings")
            return State(
                bot_token=data.get("bot_token"),
                chat_ids=[int(c) for c in data.get("chat_ids", [])],
                armed=bool(data.get("armed", True)),
                camera_alerted=bool(data.get("camera_alerted", False)),
                muted_until=_opt_float(data.get("muted_until")),
                alive_at=_opt_float(data.get("alive_at")),
                news=list(news),
                status_messages={int(k): int(v) for k, v in data.get("status_messages", {}).items()},
                storage_told=int(data.get("storage_told", 0)),
            )
        except (ValueError, TypeError, AttributeError) as exc:
            raise StateError(f"{self.path} is damaged ({exc}). Fix or delete it, then run setup again.") from exc

    def save(self, state: State) -> None:
        """Write atomically: a crash mid-write never leaves a half-written file."""
        with self._lock:
            self._write(state)

    def update(self, change: Callable[[State], None]) -> State:
        """Load fresh, apply `change`, save; all under the lock shared by every store on this path."""
        with self._lock:
            state = self.load()
            change(state)
            self._write(state)
            return state

    def _write(self, state: State) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        payload = {"bot_token": state.bot_token, "chat_ids": list(state.chat_ids), "armed": state.armed,
                   "camera_alerted": state.camera_alerted, "muted_until": state.muted_until,
                   "alive_at": state.alive_at, "news": list(state.news),
                   "status_messages": {str(k): v for k, v in state.status_messages.items()},
                   "storage_told": state.storage_told}
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
