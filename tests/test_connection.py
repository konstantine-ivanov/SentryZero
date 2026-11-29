import pytest

from sentryzero.connection import ConnectionWatch, Outage, WatchedClient
from sentryzero.telegram import (NullTelegramClient, TelegramAuthError, TelegramChatError,
                               TelegramConflict, TelegramError, TelegramMessageGone)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make():
    clock, downs, backs = FakeClock(), [], []
    w = ConnectionWatch(clock=clock, monotonic=clock, on_down=downs.append, on_back=backs.append)
    return clock, w, downs, backs


def test_short_blip_is_not_an_outage():
    clock, w, downs, backs = make()
    w.failed()
    clock.t = 60
    w.succeeded()
    assert backs == []


def test_outage_of_two_minutes_reports_once():
    clock, w, downs, backs = make()
    w.failed()
    clock.t = 50
    w.failed()
    clock.t = 130
    w.succeeded()
    assert backs == [Outage(0, 130)]
    w.succeeded()
    assert backs == [Outage(0, 130)]


def test_on_down_gets_the_streak_start():
    clock, w, downs, backs = make()
    clock.t = 10
    w.failed()
    clock.t = 20
    w.failed()
    assert downs == [10]


def test_down_since_only_after_min():
    clock, w, downs, backs = make()
    assert w.down_since() is None
    w.failed()
    clock.t = 119
    assert w.down_since() is None
    clock.t = 121
    assert w.down_since() == 0


def test_callback_exception_is_not_propagated():
    clock = FakeClock()

    def boom(_):
        raise ValueError("x")

    w = ConnectionWatch(clock=clock, monotonic=clock, on_down=boom, on_back=boom)
    w.failed()
    clock.t = 200
    w.succeeded()


class Flaky:
    def __init__(self):
        self.exc = None

    def send_message(self, text):
        if self.exc:
            raise self.exc
        return text


def test_watched_client_counts_network_errors_as_failures_and_chat_errors_as_reached():
    clock, w, downs, backs = make()
    c = Flaky()
    wc = WatchedClient(c, w)
    c.exc = TelegramError("net")
    with pytest.raises(TelegramError):
        wc.send_message("a")
    assert downs == [0]
    clock.t = 200
    c.exc = TelegramMessageGone("gone")
    with pytest.raises(TelegramChatError):
        wc.send_message("a")
    assert backs == [Outage(0, 200)]


@pytest.mark.parametrize("exc", [TelegramAuthError("a"), TelegramConflict("c")])
def test_auth_and_conflict_mean_reached(exc):
    clock, w, downs, backs = make()
    c = Flaky()
    wc = WatchedClient(c, w)
    c.exc = TelegramError("net")
    with pytest.raises(TelegramError):
        wc.send_message("a")
    clock.t = 150
    c.exc = exc
    with pytest.raises(type(exc)):
        wc.send_message("a")
    assert backs == [Outage(0, 150)]


def test_non_telegram_errors_pass_untouched():
    clock, w, downs, backs = make()
    c = Flaky()
    wc = WatchedClient(c, w)
    c.exc = ValueError("bug")
    with pytest.raises(ValueError):
        wc.send_message("a")
    assert downs == []
    c.exc = TelegramError("net")
    with pytest.raises(TelegramError):
        wc.send_message("a")
    clock.t = 500
    c.exc = ValueError("bug")
    with pytest.raises(ValueError):
        wc.send_message("a")
    assert backs == []


def test_success_returns_value_and_repr_is_inner():
    clock, w, downs, backs = make()
    c = Flaky()
    wc = WatchedClient(c, w)
    assert wc.send_message("hi") == "hi"
    assert repr(wc) == repr(c)


def test_watched_client_passes_attributes_through():
    w = ConnectionWatch()
    assert WatchedClient(NullTelegramClient(), w).delivers is False


def make_split():
    wall, mono, backs = FakeClock(), FakeClock(), []
    w = ConnectionWatch(clock=wall, monotonic=mono, on_back=backs.append)
    return wall, mono, w, backs


def test_forward_wall_jump_during_blip_is_not_an_outage():
    wall, mono, w, backs = make_split()
    w.failed()
    wall.t += 10000
    mono.t += 5
    assert w.down_since() is None
    w.succeeded()
    assert backs == []


def test_backward_wall_jump_during_outage_still_reports():
    wall, mono, w, backs = make_split()
    wall.t = 50000
    w.failed()
    wall.t -= 10000
    mono.t += 200
    w.succeeded()
    assert len(backs) == 1
    assert backs[0].end - backs[0].start == 200
    assert backs[0].end == 40000


def test_exact_boundary():
    for dur, fires in ((120, 1), (119.9, 0)):
        wall, mono, w, backs = make_split()
        w.failed()
        mono.t += dur
        wall.t += dur
        w.succeeded()
        assert len(backs) == fires


def test_threads_report_once():
    import threading
    wall, mono, w, backs = make_split()
    w.failed()
    mono.t += 500
    ts = [threading.Thread(target=w.succeeded) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(backs) == 1
