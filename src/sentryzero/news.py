"""News the owner hasn't been told yet, kept in state.json until a message carrying it is delivered.

While CCTV is ON, `alive_at` holds the last time it was seen alive. A clean stop sets it back to
None, so finding it set at the next ON means the last session ended without a goodbye (power cut,
kill, crash). A stop message is saved as news before it is sent and cleared once it is delivered,
so a stop the owner never received is told at the next ON instead of never.
"""

from __future__ import annotations

import logging
from datetime import datetime

from sentryzero.state import State, StateStore

log = logging.getLogger(__name__)

# The online message carries all the news and a Telegram message holds at most 4096 characters, so
# only the newest lines are kept (an over-long message would be refused, and so never cleared).
NEWS_MAX = 10


def when_text(ts: float, now: float) -> str:
    """`HH:MM` on the same local day as `now`, otherwise like `26 Nov 14:30`."""
    t = datetime.fromtimestamp(ts)
    if t.date() == datetime.fromtimestamp(now).date():
        return t.strftime("%H:%M")
    return f"{t.day} {t:%b} {t:%H:%M}"  # 6 Nov, not 06 Nov


def no_goodbye_line(when: str) -> str:
    return f"⚠️ Last time SentryZero stopped without saying so (power cut or crash?). Last seen alive {when}."


def undelivered_stop_line(when: str, reason: str | None = None) -> str:
    why = f" ({reason})" if reason else ""
    return f"Last time: stopped {when}{why}, but there was no internet to tell you."


def _add(state: State, line: str) -> None:
    if line not in state.news:
        state.news.append(line)
    _trim(state)


def _trim(state: State) -> None:
    extra = len(state.news) - NEWS_MAX
    if extra > 0:
        log.warning("Too much news for one message; dropping the %d oldest line(s)", extra)
        del state.news[:extra]


class NewsLedger:
    """The "not told yet" lines and the last-seen-alive time. Every write goes through update()."""

    def __init__(self, store: StateStore):
        self._store = store

    def start(self, now: float) -> list[str]:
        """CCTV goes ON: a session still marked as running ended without a goodbye. Returns all the
        news to tell now."""
        lines: list[str] = []

        def change(state: State) -> None:
            if state.alive_at is not None:
                _add(state, no_goodbye_line(when_text(state.alive_at, now)))
            _trim(state)
            state.alive_at = now
            lines.extend(state.news)

        self._store.update(change)
        return lines

    def alive(self, now: float) -> None:
        self._store.update(lambda state: setattr(state, "alive_at", now))

    def add(self, line: str) -> None:
        self._store.update(lambda state: _add(state, line))

    def clear(self, lines: list[str]) -> None:
        """These lines reached the owner."""
        def change(state: State) -> None:
            state.news = [n for n in state.news if n not in lines]

        self._store.update(change)

    def end(self) -> None:
        """CCTV stopped with a goodbye: the session is no longer running."""
        self._store.update(lambda state: setattr(state, "alive_at", None))

    def pending(self) -> list[str]:
        return list(self._store.load().news)
