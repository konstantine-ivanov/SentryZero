"""A small Telegram Bot API client: just the calls SentryZero needs.

The bot token is a password. It never appears in repr() or in error messages.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import requests

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # Telegram's limit for files sent by bots


class TelegramError(RuntimeError):
    """A Telegram call failed (network down, bad request, ...)."""


class TelegramAuthError(TelegramError):
    """The bot token is wrong or was revoked."""


class TelegramConflict(TelegramError):
    """Another program is already polling this bot (two copies running?)."""


class TelegramChatError(TelegramError):
    """This one chat can't receive messages (blocked the bot, left the group, ...). Retrying won't help."""


class TelegramNotModified(TelegramChatError):
    """An edit changed nothing: the message already has this text."""


class TelegramMessageGone(TelegramChatError):
    """The message to edit no longer exists (deleted by the user)."""


class TelegramClient:
    def __init__(self, token: str, session: requests.Session | None = None,
                 base_url: str = "https://api.telegram.org"):
        self._token = token
        self._session = session or requests.Session()
        self.base_url = base_url

    def __repr__(self) -> str:
        return f"TelegramClient(base_url={self.base_url!r})"

    def get_me(self) -> dict:
        return self._call("getMe", {})

    def get_updates(self, offset: int | None = None, timeout_s: int = 30) -> list[dict]:
        data: dict[str, Any] = {"timeout": timeout_s, "allowed_updates": '["message"]'}
        if offset is not None:
            data["offset"] = offset
        return self._call("getUpdates", data, timeout=timeout_s + 10)

    def send_message(self, chat_id: int, text: str, silent: bool = False) -> dict:
        data: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if silent:
            data["disable_notification"] = "true"
        return self._call("sendMessage", data)

    def edit_message_text(self, chat_id: int, message_id: int, text: str) -> None:
        self._call("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text})

    def pin_chat_message(self, chat_id: int, message_id: int) -> None:
        self._call("pinChatMessage", {"chat_id": chat_id, "message_id": message_id,
                                      "disable_notification": "true"})

    def unpin_chat_message(self, chat_id: int, message_id: int) -> None:
        self._call("unpinChatMessage", {"chat_id": chat_id, "message_id": message_id})

    def send_photo(self, chat_id: int, jpeg: bytes, caption: str = "", silent: bool = False) -> dict:
        data: dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        if silent:
            data["disable_notification"] = "true"
        return self._call("sendPhoto", data, files={"photo": ("snapshot.jpg", jpeg, "image/jpeg")})

    def edit_message_media(self, chat_id: int, message_id: int, jpeg: bytes, caption: str = "") -> None:
        media = json.dumps({"type": "photo", "media": "attach://photo", "caption": caption})
        self._call("editMessageMedia", {"chat_id": chat_id, "message_id": message_id, "media": media},
                   files={"photo": ("snapshot.jpg", jpeg, "image/jpeg")})

    def send_video(self, chat_id: int, path: Path, caption: str = "") -> None:
        path = Path(path)
        if path.stat().st_size > MAX_UPLOAD_BYTES:
            raise ValueError(f"{path.name} is larger than Telegram's 50 MB limit")
        with open(path, "rb") as f:
            self._call("sendVideo", {"chat_id": chat_id, "caption": caption, "supports_streaming": "true"},
                       files={"video": (path.name, f, "video/mp4")})

    def _call(self, method: str, data: dict, files: dict | None = None, timeout: float = 60) -> Any:
        url = f"{self.base_url}/bot{self._token}/{method}"
        try:
            response = self._session.post(url, data=data, files=files, timeout=timeout)
        except requests.RequestException as exc:
            raise TelegramError(f"{method}: network error: {self._redact(str(exc))}") from None

        status = response.status_code
        if status in (401, 404):
            raise TelegramAuthError(f"{method}: the bot token was rejected (HTTP {status})")
        if status == 409:
            raise TelegramConflict(f"{method}: another program is already reading this bot's messages")
        try:
            body = response.json()
        except ValueError:
            raise TelegramError(f"{method}: unexpected reply (HTTP {status})") from None
        if not body.get("ok"):
            description = self._redact(str(body.get("description", "unknown error")))
            if status in (400, 403):  # the request itself can't succeed: blocked bot, chat gone, ...
                if "message is not modified" in description:
                    raise TelegramNotModified(f"{method}: {description}")
                if "message to edit not found" in description:
                    raise TelegramMessageGone(f"{method}: {description}")
                raise TelegramChatError(f"{method}: {description}")
            raise TelegramError(f"{method}: {description}")
        return body.get("result")

    def _redact(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text


class NullTelegramClient:
    """Stands in for TelegramClient in "record only" mode: sends nothing and receives nothing."""

    delivers = False   # nothing reaches a phone, so nothing may be marked as sent

    def __repr__(self) -> str:
        return "NullTelegramClient()"

    def get_me(self) -> dict:
        return {"username": ""}

    def get_updates(self, offset: int | None = None, timeout_s: int = 30) -> list[dict]:
        time.sleep(min(max(timeout_s, 0), 1.0))
        return []

    def send_message(self, chat_id: int, text: str, silent: bool = False) -> dict:
        return {"message_id": 0}

    def edit_message_text(self, chat_id: int, message_id: int, text: str) -> None:
        pass

    def pin_chat_message(self, chat_id: int, message_id: int) -> None:
        pass

    def unpin_chat_message(self, chat_id: int, message_id: int) -> None:
        pass

    def send_photo(self, chat_id: int, jpeg: bytes, caption: str = "", silent: bool = False) -> dict:
        return {"message_id": 0}

    def edit_message_media(self, chat_id: int, message_id: int, jpeg: bytes, caption: str = "") -> None:
        pass

    def send_video(self, chat_id: int, path: Path, caption: str = "") -> None:
        pass
