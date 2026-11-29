"""Telegram commands: turns incoming messages into replies and actions.

Pure routing: everything it changes goes through the BotActions it is given, so it can
be tested without a camera or a network. Unpaired chats can only /start and /pair.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

from sentryzero.get_command import get_reply
from sentryzero.mute import MUTE_USAGE, parse_mute_minutes
from sentryzero.pairing import PairingCodes
from sentryzero.telegram import TelegramAuthError, TelegramConflict, TelegramError

log = logging.getLogger(__name__)

IGNORE_GRACE_S = 5  # clock difference allowed between Telegram and the device

HELP_TEXT = ("SentryZero commands:\n"
             "/arm – start watching\n"
             "/disarm – stop watching\n"
             "/snap – photo right now\n"
             "/status – camera status\n"
             "/get – a recording: /get 14:12, or /get for the latest\n"
             "/mute – hold back person alerts for 1 h (/mute 30m, /mute 2h)\n"
             "/unmute – send person alerts again")
ARMED_TEXT = "🟢 Armed."
DISARMED_TEXT = "⚪ Disarmed."
NOT_READY_TEXT = "Camera not ready."
ALREADY_PAIRED_TEXT = "This chat is already paired."
PAIRED_TEXT = "✅ Paired. You'll get alerts here. Send /help for commands."
WRONG_CODE_TEXT = "❌ Wrong or expired code."
START_HINT_TEXT = ("👋 This is a SentryZero camera. To link this chat, open pairing on the device "
                   "and send /pair <code>.")


class BotActions(Protocol):
    def arm(self) -> None: ...
    def disarm(self) -> None: ...
    def snapshot(self) -> bytes | None: ...
    def status_text(self) -> str: ...
    def authorized_chats(self) -> set[int]: ...
    def add_chat(self, chat_id: int) -> None: ...
    def mute(self, minutes: int) -> str: ...   # returns the reply
    def unmute(self) -> str: ...               # returns the reply


@dataclass(frozen=True)
class Reply:
    chat_id: int
    text: str | None = None
    photo: bytes | None = None
    caption: str = ""
    video: Path | None = None


def _local_time() -> str:
    return datetime.now().strftime("%H:%M:%S")


class CommandRouter:
    def __init__(self, pairing: PairingCodes, actions: BotActions, now_text: Callable[[], str] = _local_time,
                 clock: Callable[[], datetime] = datetime.now):
        self.pairing = pairing
        self.actions = actions
        self.now_text = now_text
        self.clock = clock

    def handle_update(self, update: dict) -> list[Reply]:
        message = update.get("message") or {}
        text = message.get("text")
        chat_id = (message.get("chat") or {}).get("id")
        if not text or chat_id is None:
            return []
        parts = text.strip().split()
        command = parts[0].split("@")[0].lower() if parts else ""
        argument = parts[1] if len(parts) > 1 else ""

        if chat_id not in self.actions.authorized_chats():
            return self._from_stranger(chat_id, command, argument)
        return [self._from_owner(chat_id, command, parts[1:])]

    def _from_stranger(self, chat_id: int, command: str, argument: str) -> list[Reply]:
        if command == "/start":
            return [Reply(chat_id, text=START_HINT_TEXT)]
        if command == "/pair":
            if argument and self.pairing.try_code(argument):
                self.actions.add_chat(chat_id)
                return [Reply(chat_id, text=PAIRED_TEXT)]
            return [Reply(chat_id, text=WRONG_CODE_TEXT)]
        return []  # say nothing to strangers

    def _from_owner(self, chat_id: int, command: str, words: list[str]) -> Reply:
        """words: what follows the command."""
        if command == "/arm":
            self.actions.arm()
            return Reply(chat_id, text=ARMED_TEXT)
        if command == "/disarm":
            self.actions.disarm()
            return Reply(chat_id, text=DISARMED_TEXT)
        if command == "/snap":
            jpeg = self.actions.snapshot()
            if jpeg is None:  # actions may say why, e.g. "Watching is off." in the screen app
                return Reply(chat_id, text=getattr(self.actions, "snap_unavailable_text", NOT_READY_TEXT))
            return Reply(chat_id, photo=jpeg, caption=f"📷 Snapshot · {self.now_text()}")
        if command == "/status":
            return Reply(chat_id, text=self.actions.status_text())
        if command == "/get":
            text, video, caption = get_reply(getattr(self.actions, "clips_dir", None), words, self.clock(),
                                       getattr(self.actions, "recording_path", None))
            if video is not None:
                return Reply(chat_id, video=video, caption=caption)
            return Reply(chat_id, text=text)
        if command == "/mute":
            minutes = parse_mute_minutes("".join(words))  # "/mute 2 h" is "/mute 2h"
            if minutes is None:
                return Reply(chat_id, text=MUTE_USAGE)
            return Reply(chat_id, text=self.actions.mute(minutes))
        if command == "/unmute":
            return Reply(chat_id, text=self.actions.unmute())
        if command == "/pair":
            return Reply(chat_id, text=ALREADY_PAIRED_TEXT)
        return Reply(chat_id, text=HELP_TEXT)


class BotPoller:
    """Long-polls Telegram for commands and sends the router's replies.

    Lives here, not in service.py, so the screen app can listen for /arm while CCTV is OFF
    without loading OpenCV.
    """

    def __init__(self, client, router: CommandRouter, offset: int | None = None,
                 ignore_before: float | None = None):
        """ignore_before: Unix time; commands sent before it are skipped, even when skip_pending()
        couldn't reach Telegram (an hours-old /disarm must not act once the network is back)."""
        self._client = client
        self._router = router
        self._offset = offset
        self.ignore_before = ignore_before
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def offset(self) -> int | None:
        """The next update to ask for; earlier ones are done."""
        return self._offset

    def skip_pending(self) -> int | None:
        """Drop commands sent before now (e.g. while the app was closed). Returns the new offset."""
        try:
            updates = self._client.get_updates(offset=-1, timeout_s=0)   # -1: only the newest one
        except TelegramError as exc:
            log.warning("Couldn't skip old Telegram commands: %s", exc)
            return self._offset
        if updates:
            self._offset = updates[-1]["update_id"] + 1
        return self._offset

    def poll_once(self) -> None:
        for update in self._client.get_updates(offset=self._offset):
            self._offset = update["update_id"] + 1
            if self._too_old(update):
                log.info("Skipping a Telegram command sent before SentryZero started listening")
                continue
            for reply in self._router.handle_update(update):
                self._send(reply)

    def _too_old(self, update: dict) -> bool:
        if self.ignore_before is None:
            return False
        date = (update.get("message") or {}).get("date")
        return isinstance(date, (int, float)) and date < self.ignore_before - IGNORE_GRACE_S

    def _send(self, reply: Reply) -> None:
        try:
            if reply.photo is not None:
                self._client.send_photo(reply.chat_id, reply.photo, caption=reply.caption)
            elif reply.video is not None:
                self._client.send_video(reply.chat_id, reply.video, caption=reply.caption)
            else:
                self._client.send_message(reply.chat_id, reply.text)
        except TelegramAuthError:
            raise
        except (TelegramError, OSError, ValueError) as exc:
            log.warning("Couldn't reply to chat %s: %s", reply.chat_id, exc)

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bot-poller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()  # an in-flight long poll ends on its own within its timeout

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except TelegramAuthError as exc:
                log.error("Telegram rejected the bot token; commands are off: %s", exc)
                return
            except TelegramConflict:
                log.warning("Another copy of SentryZero is reading this bot's messages; retrying in 30 s")
                self._stop.wait(30)
            except TelegramError as exc:
                log.warning("Telegram unreachable (%s); retrying in 5 s", exc)
                self._stop.wait(5)
            except Exception:
                log.exception("Bot poller error")
                self._stop.wait(5)
