"""Is Telegram ready? The screens show this, and it must never claim "OK" without proof.

OK only after Telegram itself accepted the bot token (getMe). Checking needs the internet, so
the app runs it in the background and shows CHECKING meanwhile.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable

from sentryzero.state import State, StateStore
from sentryzero.telegram import TelegramAuthError, TelegramError

log = logging.getLogger(__name__)

NOT_SET = "NOT_SET"      # no bot token saved yet
NO_CHAT = "NO_CHAT"      # token saved, no phone paired
REJECTED = "REJECTED"    # Telegram says the token is wrong (revoked, mistyped)
OFFLINE = "OFFLINE"      # set up, but Telegram can't be reached right now
OK = "OK"
CHECKING = "CHECKING"


@dataclass(frozen=True)
class TelegramHealth:
    state: str
    bot_name: str = ""


def ask_telegram(token: str, make_client: Callable[[str], object]) -> TelegramHealth:
    """Telegram's own answer for this token: OK (with the bot's name), REJECTED or OFFLINE."""
    try:
        me = make_client(token).get_me()
    except TelegramAuthError:
        return TelegramHealth(REJECTED)
    except TelegramError:
        return TelegramHealth(OFFLINE)
    return TelegramHealth(OK, (me or {}).get("username", ""))


def combine(state: State, answer: TelegramHealth) -> TelegramHealth:
    """What the screens show: the saved state (token? paired phone?) plus Telegram's answer."""
    if not state.bot_token:
        return TelegramHealth(NOT_SET)
    if answer.state in (REJECTED, CHECKING):
        return answer
    if not state.chat_ids:
        return TelegramHealth(NO_CHAT, answer.bot_name)
    return answer


def check_telegram(state: State, make_client: Callable[[str], object]) -> TelegramHealth:
    if not state.bot_token:
        return TelegramHealth(NOT_SET)
    return combine(state, ask_telegram(state.bot_token, make_client))


class TelegramHealthChecker:
    """Only Telegram's answer is kept (for the token it was asked about). The saved state is read
    each time, so a phone paired a moment ago, or a new token, shows at once."""

    def __init__(self, store: StateStore, make_client: Callable[[str], object], threaded: bool = True):
        self._store = store
        self._make_client = make_client
        self._threaded = threaded
        self._answer: tuple[str, TelegramHealth] | None = None   # (token asked about, answer)
        self._lock = threading.Lock()

    def current(self) -> TelegramHealth:
        try:
            state = self._store.load()
        except Exception:
            return TelegramHealth(OFFLINE)
        with self._lock:
            answer = self._answer
        if answer is None or answer[0] != state.bot_token:
            return combine(state, TelegramHealth(CHECKING))
        return combine(state, answer[1])

    def refresh(self) -> None:
        if self._threaded:
            threading.Thread(target=self._check, name="telegram-health", daemon=True).start()
        else:
            self._check()

    def _check(self) -> None:
        try:
            token = self._store.load().bot_token
        except Exception:
            log.exception("Telegram check failed: couldn't read the saved state")
            return
        if not token:
            return
        try:
            answer = ask_telegram(token, self._make_client)
        except Exception:
            log.exception("Telegram check failed")
            answer = TelegramHealth(OFFLINE)
        with self._lock:
            self._answer = (token, answer)
