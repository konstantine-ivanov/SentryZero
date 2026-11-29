"""The status photo of a person's stay: one silent photo per chat, edited as the stay goes on."""

from __future__ import annotations

from sentryzero.telegram import TelegramMessageGone, TelegramNotModified


class StayBoard:
    """Runs on the notifier thread. Errors other than "not modified" and "message gone" propagate
    (the notifier retries)."""

    def __init__(self, client):
        self._client = client
        self._key: int | None = None
        self._ids: dict[int, int] = {}  # chat -> message id of the current key

    def update(self, chat_id: int, key: int, jpeg: bytes, caption: str) -> None:
        if key != self._key:  # a new stay (or a new status message after an unmute)
            self._key = key
            self._ids = {}
        message_id = self._ids.get(chat_id)
        if message_id is not None:
            try:
                self._client.edit_message_media(chat_id, message_id, jpeg, caption)
                return
            except TelegramNotModified:
                return
            except TelegramMessageGone:
                pass
        self._ids[chat_id] = self._client.send_photo(chat_id, jpeg, caption, silent=True)["message_id"]
