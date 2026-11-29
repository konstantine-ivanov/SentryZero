from datetime import datetime

from sentryzero.news import NEWS_MAX, NewsLedger, when_text
from sentryzero.state import State, StateStore

NOW = datetime(2026, 11, 19, 14, 32, 5).timestamp()
AT_1430 = datetime(2026, 11, 19, 14, 30).timestamp()


def make_store(tmp_path, **state) -> StateStore:
    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [42], **state))
    return store


def test_when_text_same_day_and_other_day():
    assert when_text(datetime(2026, 11, 19, 8, 5).timestamp(), NOW) == "08:05"
    assert when_text(datetime(2026, 11, 18, 14, 30).timestamp(), NOW) == "18 Nov 14:30"
    assert when_text(NOW, NOW) == "14:32"


def test_when_text_other_day_has_no_leading_zero():
    assert when_text(datetime(2026, 11, 6, 14, 30).timestamp(), NOW) == "6 Nov 14:30"
    assert when_text(datetime(2026, 11, 6, 9, 5).timestamp(), NOW) == "6 Nov 09:05"


def test_start_moves_a_missing_goodbye_into_the_news(tmp_path):
    store = make_store(tmp_path, alive_at=AT_1430,
                       news=["Last time: stopped 09:00, but there was no internet to tell you."])
    lines = NewsLedger(store).start(NOW)
    assert lines == [
        "Last time: stopped 09:00, but there was no internet to tell you.",
        "⚠️ Last time SentryZero stopped without saying so (power cut or crash?). Last seen alive 14:30."]
    state = store.load()
    assert state.news == lines and state.alive_at == NOW


def test_start_after_a_clean_stop_has_no_news(tmp_path):
    store = make_store(tmp_path)
    assert NewsLedger(store).start(NOW) == []
    assert store.load().alive_at == NOW


def test_clear_removes_only_the_given_lines(tmp_path):
    store = make_store(tmp_path, news=["a", "b", "c"])
    NewsLedger(store).clear(["a", "c", "not there"])
    assert store.load().news == ["b"]


def test_add_skips_duplicates(tmp_path):
    store = make_store(tmp_path, news=["a"])
    ledger = NewsLedger(store)
    ledger.add("b")
    ledger.add("a")
    ledger.add("b")
    assert store.load().news == ["a", "b"] and ledger.pending() == ["a", "b"]


def test_end_clears_alive_at(tmp_path):
    store = make_store(tmp_path)
    ledger = NewsLedger(store)
    ledger.alive(NOW)
    assert store.load().alive_at == NOW
    ledger.end()
    assert store.load().alive_at is None


def test_news_keeps_only_the_newest_lines(tmp_path, caplog):
    # The online message carries all the news, and a Telegram message holds at most 4096 characters.
    store = make_store(tmp_path)
    ledger = NewsLedger(store)
    for n in range(12):
        ledger.add(f"line {n}")
    assert NEWS_MAX == 10
    assert store.load().news == [f"line {n}" for n in range(2, 12)]
    assert "dropping the 1 oldest" in caplog.text


def test_start_keeps_the_missing_goodbye_when_the_news_is_full(tmp_path):
    saved = [f"line {n}" for n in range(10)]
    store = make_store(tmp_path, alive_at=AT_1430, news=saved)
    lines = NewsLedger(store).start(NOW)
    goodbye = "⚠️ Last time SentryZero stopped without saying so (power cut or crash?). Last seen alive 14:30."
    assert lines == saved[1:] + [goodbye]
    assert store.load().news == lines


def test_ledger_keeps_the_rest_of_the_state(tmp_path):
    store = make_store(tmp_path, armed=False, muted_until=NOW + 60)
    ledger = NewsLedger(store)
    ledger.start(NOW)
    ledger.add("a")
    ledger.end()
    state = store.load()
    assert (state.bot_token, state.chat_ids, state.armed, state.muted_until) == ("123:abc", [42], False, NOW + 60)
