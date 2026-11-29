import pytest

from sentryzero.stay_board import StayBoard
from sentryzero.telegram import TelegramChatError, TelegramMessageGone, TelegramNotModified


class FakeClient:
    def __init__(self):
        self.calls = []
        self.next_id = 100
        self.edit_error = None

    def send_photo(self, chat_id, jpeg, caption="", silent=False):
        self.calls.append(("send", chat_id, jpeg, caption, silent))
        self.next_id += 1
        return {"message_id": self.next_id}

    def edit_message_media(self, chat_id, message_id, jpeg, caption=""):
        self.calls.append(("edit", chat_id, message_id, jpeg, caption))
        if self.edit_error:
            raise self.edit_error


def test_stay_board_creates_then_edits():
    c = FakeClient()
    board = StayBoard(c)
    board.update(1, 10, b"a", "one")
    board.update(1, 10, b"b", "two")
    assert c.calls == [("send", 1, b"a", "one", True), ("edit", 1, 101, b"b", "two")]


def test_stay_board_new_key_new_message():
    c = FakeClient()
    board = StayBoard(c)
    board.update(1, 10, b"a", "one")
    board.update(1, 11, b"b", "two")
    assert [x[0] for x in c.calls] == ["send", "send"]


def test_stay_board_keeps_chats_apart():
    c = FakeClient()
    board = StayBoard(c)
    board.update(1, 10, b"a", "x")
    board.update(2, 10, b"a", "x")
    assert [x[0] for x in c.calls] == ["send", "send"]


def test_stay_board_recreates_a_deleted_message():
    c = FakeClient()
    board = StayBoard(c)
    board.update(1, 10, b"a", "one")
    c.edit_error = TelegramMessageGone("gone")
    board.update(1, 10, b"b", "two")
    c.edit_error = None
    board.update(1, 10, b"c", "three")
    assert [x[0] for x in c.calls] == ["send", "edit", "send", "edit"]
    assert c.calls[3][2] == 102


def test_stay_board_ignores_not_modified():
    c = FakeClient()
    board = StayBoard(c)
    board.update(1, 10, b"a", "one")
    c.edit_error = TelegramNotModified("same")
    board.update(1, 10, b"a", "one")
    assert [x[0] for x in c.calls] == ["send", "edit"]


def test_stay_board_other_errors_propagate():
    c = FakeClient()
    board = StayBoard(c)
    board.update(1, 10, b"a", "one")
    c.edit_error = TelegramChatError("blocked")
    with pytest.raises(TelegramChatError):
        board.update(1, 10, b"b", "two")
