import pytest

from sentryzero.state import State, StateStore
from sentryzero.still_alive import StatusBoard
from sentryzero.telegram import (TelegramChatError, TelegramError,
                               TelegramMessageGone, TelegramNotModified)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.errors = {}  # method -> list of exceptions to raise (FIFO)
        self.next_id = 100

    def _maybe_raise(self, method):
        queue = self.errors.get(method)
        if queue:
            raise queue.pop(0)

    def send_message(self, chat_id, text, silent=False):
        self.calls.append(("send", chat_id, text, silent))
        self._maybe_raise("send")
        mid = self.next_id
        self.next_id += 1
        return {"message_id": mid}

    def edit_message_text(self, chat_id, message_id, text):
        self.calls.append(("edit", chat_id, message_id, text))
        self._maybe_raise("edit")

    def pin_chat_message(self, chat_id, message_id):
        self.calls.append(("pin", chat_id, message_id))
        self._maybe_raise("pin")

    def unpin_chat_message(self, chat_id, message_id):
        self.calls.append(("unpin", chat_id, message_id))
        self._maybe_raise("unpin")


@pytest.fixture
def store(tmp_path):
    return StateStore(tmp_path / "s.json")


def test_first_update_sends_silently_pins_and_saves_the_id(store):
    c = FakeClient()
    StatusBoard(c, store).update(1, "a")
    assert c.calls == [("send", 1, "a", True), ("pin", 1, 100)]
    assert store.load().status_messages == {1: 100}


def test_later_updates_edit_the_same_message(store):
    c = FakeClient()
    board = StatusBoard(c, store)
    board.update(1, "a")
    board.update(1, "b")
    assert c.calls[-1] == ("edit", 1, 100, "b")


def test_previous_sessions_message_is_unpinned(store):
    store.update(lambda s: s.status_messages.update({1: 5}))
    c = FakeClient()
    StatusBoard(c, store).update(1, "a")
    assert c.calls[-1] == ("unpin", 1, 5)
    assert store.load().status_messages == {1: 100}


def test_not_modified_is_ignored(store):
    c = FakeClient()
    board = StatusBoard(c, store)
    board.update(1, "a")
    c.errors["edit"] = [TelegramNotModified("same")]
    board.update(1, "a")
    assert [x[0] for x in c.calls].count("send") == 1


def test_deleted_message_is_replaced_and_pinned(store):
    c = FakeClient()
    board = StatusBoard(c, store)
    board.update(1, "a")
    c.errors["edit"] = [TelegramMessageGone("gone")]
    board.update(1, "b")
    assert c.calls[-2:] == [("send", 1, "b", True), ("pin", 1, 101)]
    assert store.load().status_messages == {1: 101}


def test_pin_refused_still_edits_later(store):
    c = FakeClient()
    c.errors["pin"] = [TelegramChatError("not enough rights")]
    board = StatusBoard(c, store)
    board.update(1, "a")
    board.update(1, "b")
    assert c.calls[-1] == ("edit", 1, 100, "b")


def test_unpin_failure_is_logged_not_raised(store):
    store.update(lambda s: s.status_messages.update({1: 5}))
    c = FakeClient()
    c.errors["unpin"] = [TelegramError("boom")]
    StatusBoard(c, store).update(1, "a")
    assert store.load().status_messages == {1: 100}


def test_send_failure_propagates_for_retry(store):
    c = FakeClient()
    c.errors["send"] = [TelegramError("down")]
    with pytest.raises(TelegramError):
        StatusBoard(c, store).update(1, "a")
    assert store.load().status_messages == {}


def test_edit_failure_propagates_for_retry(store):
    c = FakeClient()
    board = StatusBoard(c, store)
    board.update(1, "a")
    c.errors["edit"] = [TelegramError("down")]
    with pytest.raises(TelegramError):
        board.update(1, "b")


class ReadOnlyStore(StateStore):
    """state.json can't be written (read-only or full SD card)."""

    def update(self, change):
        raise OSError("read-only file system")


def test_a_failed_save_still_edits_the_one_message(tmp_path):
    c = FakeClient()
    board = StatusBoard(c, ReadOnlyStore(tmp_path / "s.json"))
    for text in ("a", "b", "c"):
        board.update(1, text)                         # the failed write is logged, never raised
    assert [x[0] for x in c.calls] == ["send", "pin", "edit", "edit"]
    assert c.calls[-1] == ("edit", 1, 100, "c")


def test_a_failed_save_never_holds_back_a_person_photo(tmp_path):
    from sentryzero.notifier import Notifier

    class Client(FakeClient):
        def send_photo(self, chat_id, jpeg, caption=""):
            self.calls.append(("photo", chat_id, caption))

    c = Client()
    n = Notifier(c, lambda: [1], clock=lambda: 0.0, board=StatusBoard(c, ReadOnlyStore(tmp_path / "s.json")))
    n.status(lambda: "a")
    n.photo(b"jpg", "🚶 Person detected · 14:32:05")
    assert n.drain_once() is True                     # the status went out
    assert n.drain_once() is True                     # the photo goes out next, no waiting for a retry
    assert ("photo", 1, "🚶 Person detected · 14:32:05") in c.calls
    assert [x[0] for x in c.calls].count("send") == 1


# -- STILL-ALIVE MSG OFF: the message an earlier session pinned is unpinned at the next ON ------------

def test_unpin_old_unpins_and_forgets_the_saved_message(store):
    store.update(lambda s: s.status_messages.update({1: 5, 2: 6}))
    c = FakeClient()
    StatusBoard(c, store).unpin_old(1)
    assert c.calls == [("unpin", 1, 5)]
    assert store.load().status_messages == {2: 6}


def test_unpin_old_keeps_the_id_on_a_network_error(store):
    store.update(lambda s: s.status_messages.update({1: 5}))
    c = FakeClient()
    c.errors["unpin"] = [TelegramError("network error")]
    StatusBoard(c, store).unpin_old(1)                # logged, never raised: the next ON tries again
    assert store.load().status_messages == {1: 5}


@pytest.mark.parametrize("error", [TelegramMessageGone("message to unpin not found"),
                                   TelegramChatError("bot was blocked by the user")])
def test_unpin_old_forgets_the_id_when_the_message_or_chat_is_gone(store, error):
    store.update(lambda s: s.status_messages.update({1: 5}))
    c = FakeClient()
    c.errors["unpin"] = [error]
    StatusBoard(c, store).unpin_old(1)
    assert store.load().status_messages == {}


def test_unpin_old_does_nothing_without_a_saved_message(store):
    c = FakeClient()
    StatusBoard(c, store).unpin_old(1)
    assert c.calls == []


def test_unpin_old_never_raises_when_state_json_cant_be_written(tmp_path):
    StateStore(tmp_path / "s.json").update(lambda s: s.status_messages.update({1: 5}))
    c = FakeClient()
    StatusBoard(c, ReadOnlyStore(tmp_path / "s.json")).unpin_old(1)
    assert c.calls == [("unpin", 1, 5)]
