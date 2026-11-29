import json
import os
import sys
import threading

import pytest

from sentryzero.state import State, StateError, StateStore


def test_missing_file_gives_fresh_armed_state(tmp_path):
    assert StateStore(tmp_path / "s.json").load() == State(None, [], True)


def test_roundtrip_creates_parent_dirs(tmp_path):
    st = StateStore(tmp_path / "a" / "s.json")
    st.save(State("123:abc", [42, 7], False))
    assert st.load() == State("123:abc", [42, 7], False)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_saved_file_is_private(tmp_path):
    st = StateStore(tmp_path / "s.json")
    st.save(State("t", [1], True))
    assert oct(os.stat(tmp_path / "s.json").st_mode & 0o777) == "0o600"


def test_corrupt_file_raises_instead_of_losing_token(tmp_path):
    (tmp_path / "s.json").write_text("{not json")
    with pytest.raises(StateError):
        StateStore(tmp_path / "s.json").load()


def test_camera_alerted_round_trips_and_defaults_to_false(tmp_path):
    store = StateStore(tmp_path / "s.json")
    store.save(State("t", [1], True, camera_alerted=True))
    assert store.load().camera_alerted is True
    (tmp_path / "old.json").write_text(json.dumps({"bot_token": "t", "chat_ids": [1], "armed": True}))
    assert StateStore(tmp_path / "old.json").load().camera_alerted is False


def test_new_fields_round_trip(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("t", [1], True, muted_until=1000.5, alive_at=900.0, news=["a"], status_messages={1: 77}))
    s = store.load()
    assert (s.muted_until, s.alive_at, s.news, s.status_messages) == (1000.5, 900.0, ["a"], {1: 77})


def test_old_state_file_without_new_fields_loads(tmp_path):
    p = tmp_path / "state.json"
    p.write_text('{"bot_token": "t", "chat_ids": [1], "armed": true}', encoding="utf-8")
    s = StateStore(p).load()
    assert (s.muted_until, s.alive_at, s.news, s.status_messages) == (None, None, [], {})


def test_update_keeps_what_another_store_wrote(tmp_path):
    a, b = StateStore(tmp_path / "state.json"), StateStore(tmp_path / "state.json")
    a.save(State("t", [1], True))
    a.update(lambda s: s.news.append("x"))
    b.update(lambda s: setattr(s, "armed", False))
    s = a.load()
    assert s.news == ["x"] and s.armed is False


def test_updates_from_two_threads_lose_nothing(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State())
    def add(): [store.update(lambda s: s.news.append("n")) for _ in range(50)]
    threads = [threading.Thread(target=add) for _ in range(2)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(store.load().news) == 100


def test_updates_through_separate_stores_lose_nothing(tmp_path):
    def add():
        store = StateStore(tmp_path / "state.json")
        for _ in range(50):
            store.update(lambda s: s.news.append("n"))
    threads = [threading.Thread(target=add) for _ in range(3)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(StateStore(tmp_path / "state.json").load().news) == 150


def test_update_returns_the_new_state(tmp_path):
    store = StateStore(tmp_path / "state.json")
    assert store.update(lambda s: setattr(s, "armed", False)).armed is False


def test_wrongly_typed_new_field_is_a_state_error(tmp_path):
    p = tmp_path / "state.json"
    p.write_text('{"status_messages": {"abc": 1}}', encoding="utf-8")
    with pytest.raises(StateError):
        StateStore(p).load()


def test_pairing_add_chat_keeps_fields_another_store_wrote(tmp_path):
    from sentryzero.ui.screens.telegram_setup import _PairingActions
    a, b = StateStore(tmp_path / "state.json"), StateStore(tmp_path / "state.json")
    a.save(State("t", [], True))
    actions = _PairingActions(a)
    b.update(lambda s: s.news.append("x"))
    actions.add_chat(5)
    actions.add_chat(5)
    s = b.load()
    assert s.chat_ids == [5] and s.news == ["x"]


def test_old_state_file_without_storage_told_loads(tmp_path):
    (tmp_path / "s.json").write_text('{"bot_token": "1:a", "chat_ids": [1]}')
    assert StateStore(tmp_path / "s.json").load().storage_told == 0


def test_storage_told_roundtrips(tmp_path):
    st = StateStore(tmp_path / "s.json")
    st.save(State("1:a", [1], storage_told=90))
    assert st.load().storage_told == 90
