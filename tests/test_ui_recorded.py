import numpy as np
from ui_fakes import fake_ctx

from sentryzero.ui import keys
from sentryzero.ui.keys import KeyEvent
from sentryzero.ui.screen import POP
from sentryzero.ui.screens.recorded import PlayerScreen, RecordedScreen


def K(k):
    return KeyEvent(k)


def test_rows_and_details(tmp_path):
    ctx = fake_ctx(tmp_path, clips=2)
    s = RecordedScreen()
    s.enter(ctx)
    assert len(s.items()) == 2 and s.items()[0].title.count(":") == 1
    assert "No person" in s.items()[0].detail and "not sent" in s.items()[0].detail
    s.render(None)


def test_delete_needs_two_presses(tmp_path):
    ctx = fake_ctx(tmp_path, clips=2)
    s = RecordedScreen()
    s.enter(ctx)
    s.on_key(K(keys.DEL))
    assert len(s.items()) == 2 and "PRESS DEL AGAIN" in s.items()[0].detail
    s.on_key(K(keys.DEL))
    assert len(s.items()) == 1


def test_another_key_cancels_the_delete(tmp_path):
    ctx = fake_ctx(tmp_path, clips=2)
    s = RecordedScreen()
    s.enter(ctx)
    s.on_key(K(keys.DEL))
    s.on_key(K(keys.DOWN))
    s.on_key(K(keys.UP))
    assert "PRESS DEL AGAIN" not in s.items()[0].detail
    assert len(s.items()) == 2


def test_send_without_telegram_says_so(tmp_path):
    ctx = fake_ctx(tmp_path, clips=1, health="NOT_SET")
    s = RecordedScreen()
    s.enter(ctx)
    s.on_key(K(keys.SOFT4))
    assert s.message == "TELEGRAM NOT SET UP"


def test_empty_list_renders_and_back_pops(tmp_path):
    s = RecordedScreen()
    s.enter(fake_ctx(tmp_path))
    s.render(None)
    assert s.on_key(K(keys.ESC)) == POP


class FakeVideo:
    def __init__(self, n):
        self.n, self.released = n, False

    def get(self, prop):
        return 15.0

    def read(self):
        if self.n == 0:
            return False, None
        self.n -= 1
        return True, np.zeros((720, 1280, 3), np.uint8)

    def release(self):
        self.released = True


def test_player_plays_to_the_end_and_releases(tmp_path):
    video = FakeVideo(3)
    p = PlayerScreen(tmp_path / "x.mp4", open_video=lambda path: video)
    p.enter(fake_ctx(tmp_path))
    for t in range(6):
        p.tick(t / 15)
    assert p.ended and p.render(None).size == (320, 170)
    p.leave()
    assert video.released


def test_player_pauses_under_help_and_continues_after(tmp_path):
    p = PlayerScreen(tmp_path / "x.mp4", open_video=lambda path: FakeVideo(50))
    p.enter(fake_ctx(tmp_path))
    p.pause()
    assert p.paused
    p.resume()
    assert not p.paused
    p.on_key(K(keys.SOFT1))            # the user pauses
    assert p.paused
    p.pause()
    p.resume()
    assert p.paused


def test_recorded_and_player_follow_text_rules(tmp_path, drawn_texts):
    from text_rules import assert_text_rules

    def check(s):
        drawn_texts.clear()
        s.render(None)
        assert_text_rules(drawn_texts)

    for n in (0, 1, 12):
        s = RecordedScreen()
        s.enter(fake_ctx(tmp_path / f"c{n}", clips=n))
        check(s)
    s.on_key(K(keys.DEL))                                      # the delete warning
    check(s)
    s.on_key(K(keys.ESC))
    s = RecordedScreen()
    s.enter(fake_ctx(tmp_path / "send", clips=1))
    s.message = "SENDING..."
    check(s)
    p = PlayerScreen(tmp_path / "x.mp4", open_video=lambda path: FakeVideo(3))
    p.enter(fake_ctx(tmp_path))
    p.tick(0.0)
    check(p)                                                   # playing
    p.on_key(K(keys.SOFT1))
    check(p)                                                   # paused
    p.on_key(K(keys.SOFT1))
    for t in range(1, 8):
        p.tick(t / 15)
    assert p.ended
    check(p)                                                   # ended


def test_player_shows_the_whole_frame(tmp_path):
    from sentryzero.ui import theme

    class Red(FakeVideo):
        def read(self):
            ok, f = super().read()
            return ok, None if f is None else np.full((720, 1280, 3), (0, 0, 255), np.uint8)

    p = PlayerScreen(tmp_path / "x.mp4", open_video=lambda path: Red(5))
    p.enter(fake_ctx(tmp_path))
    p.tick(0.0)
    img = p.render(None)
    assert img.getpixel((160, 21)) == (255, 0, 0) and img.getpixel((160, 142)) == (255, 0, 0)
    assert img.getpixel((25, 80)) == theme.BG
