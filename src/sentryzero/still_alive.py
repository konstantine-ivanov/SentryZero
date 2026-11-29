"""The pinned status message: created once per chat per session, then edited."""
from __future__ import annotations

import logging

from .state import State, StateStore
from .telegram import (TelegramChatError, TelegramError, TelegramMessageGone,
                       TelegramNotModified)

log = logging.getLogger(__name__)


class StatusBoard:
    """One per CCTV session. Runs on the notifier thread.

    Errors from send/edit propagate (the notifier retries); pin/unpin
    failures and a failed state.json write are only logged.
    """

    def __init__(self, client, store: StateStore):
        self._client = client
        self._store = store
        self._ids: dict[int, int] = {}  # chats created in this session

    def update(self, chat_id: int, text: str) -> None:
        message_id = self._ids.get(chat_id)
        if message_id is not None:
            try:
                self._client.edit_message_text(chat_id, message_id, text)
                return
            except TelegramNotModified:
                return
            except TelegramMessageGone:
                self._create(chat_id, text, unpin_previous=False)
                return
        self._create(chat_id, text, unpin_previous=True)

    def _create(self, chat_id: int, text: str, unpin_previous: bool) -> None:
        message_id = self._client.send_message(chat_id, text, silent=True)["message_id"]
        self._ids[chat_id] = message_id  # first: a failed save must not lead to another message
        previous: list[int | None] = [None]

        def save(state: State) -> None:
            previous[0] = state.status_messages.get(chat_id)
            state.status_messages[chat_id] = message_id

        try:  # the saved id is only needed to unpin this message at the next ON
            self._store.update(save)
        except Exception as exc:
            log.warning("could not save the status message id for %s: %s", chat_id, exc)
        try:
            self._client.pin_chat_message(chat_id, message_id)
        except TelegramError as exc:
            log.warning("could not pin status message in %s: %s", chat_id, exc)
        old = previous[0]
        if unpin_previous and old is not None and old != message_id:
            try:
                self._client.unpin_chat_message(chat_id, old)
            except TelegramError as exc:
                log.warning("could not unpin old status message in %s: %s", chat_id, exc)

    def unpin_old(self, chat_id: int) -> None:
        """STILL-ALIVE MSG is OFF: unpin the message an earlier session left pinned in this chat, and
        forget it. Never raises (so it is tried once): after a network error it stays saved, and the next
        ON tries again."""
        try:
            old = self._store.load().status_messages.get(chat_id)
            if old is None:
                return
            try:
                self._client.unpin_chat_message(chat_id, old)
            except TelegramChatError as exc:  # the message or the chat is gone: nothing left to unpin
                log.warning("old status message in %s is gone: %s", chat_id, exc)
            except TelegramError as exc:  # unreachable (or the token was rejected)
                log.warning("could not unpin old status message in %s, next ON tries again: %s", chat_id, exc)
                return

            def forget(state: State) -> None:
                if state.status_messages.get(chat_id) == old:
                    del state.status_messages[chat_id]

            self._store.update(forget)
        except Exception:
            log.exception("could not unpin or forget the old status message in %s", chat_id)
