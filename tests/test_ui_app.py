from ui_fakes import FakeKeyboard, FakeScreen, fake_ctx

from PIL import Image

from sentryzero.settings import Settings
from sentryzero.ui import keys
from sentryzero.ui.app import CLOSING_TEXT, FAST_STOP_S, App, make_camera_factory, make_detector_factory
from sentryzero.ui.display import MemoryDisplay
from sentryzero.ui.keys import KeyEvent
from sentryzero.ui.screen import EXIT, POP, STAY, push, replace
from sentryzero.ui_settings import UiSettings, UiSettingsStore


def app_with(root, events=()):
    return App(fake_ctx(), root, MemoryDisplay(), FakeKeyboard(list(events)), status=lambda: None)


def test_first_frame_is_drawn_and_nothing_more_without_changes():
    root = FakeScreen()
    app = app_with(root)
    for _ in range(5):
        app.step()
    assert len(app.display.frames) == 1


def test_push_and_pop_call_enter_and_leave():
    child = FakeScreen("child")
    root = FakeScreen("root", on_key=lambda e: push(child))
    app = app_with(root, [KeyEvent(keys.OK)])
    app.step()
    assert child.entered and not root.left
    child.on_key_fn = lambda e: POP
    app.keyboard.events.append(KeyEvent(keys.ESC))
    app.step()
    assert child.left and app.top is root


def test_exit_stops_every_screen():
    child = FakeScreen("child", on_key=lambda e: EXIT)
    root = FakeScreen("root", on_key=lambda e: push(child))
    app = app_with(root, [KeyEvent(keys.OK), KeyEvent(keys.ESC)])
    while app.step():
        pass
    assert child.stopped == [False] and root.stopped == [False]


def test_sigterm_style_stop_is_fast_and_reaches_every_screen():
    root = FakeScreen("root")
    app = app_with(root)
    app.step()
    app.request_stop(fast=True)
    assert app.step() is False
    assert root.stopped == [True] and FAST_STOP_S == 2.5


def test_sigint_stops_like_sigterm(monkeypatch):
    import signal

    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))
    root = FakeScreen("root")
    app = app_with(root)
    app.step()
    real_step = app.step
    # run() registers the handlers, then loops; stop it after the first pass
    monkeypatch.setattr(app, "step", lambda: False)
    app.run()
    assert signal.SIGTERM in handlers and signal.SIGINT in handlers

    handlers[signal.SIGINT](signal.SIGINT, None)
    assert real_step() is False
    assert root.stopped == [True]


def test_dark_screen_turns_backlight_off_and_stops_drawing():
    root = FakeScreen("root")
    app = app_with(root)
    app.step()
    root.wants_dark = True
    root.changed = True
    app.step()
    frames = len(app.display.frames)
    root.changed = True
    app.step()
    assert app.display.backlight is False and len(app.display.frames) == frames


def boom(event):
    raise ModuleNotFoundError("No module named 'sentryzero.ui.screens.testcam'")


def test_a_screen_error_does_not_close_the_app():
    root = FakeScreen("root", on_key=boom)
    app = app_with(root, [KeyEvent(keys.OK)])
    assert app.step() is True
    assert app.top is root and "ERROR" in app.toast and len(app.display.frames) == 1


def test_error_in_a_pushed_screen_goes_back_one_screen():
    class Broken(FakeScreen):
        def tick(self, now):
            raise RuntimeError("camera gone")

    child = Broken("child")
    root = FakeScreen("root", on_key=lambda e: push(child))
    app = app_with(root, [KeyEvent(keys.OK)])
    app.step()
    child.tick_interval_s = 0
    app.step()
    assert app.top is root and child.left and "ERROR" in app.toast


class GateCam:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_camera_factory_opens_the_camera_without_the_video_encoder(monkeypatch):
    import sentryzero.picamera as picamera

    calls = []
    monkeypatch.setattr(picamera, "PiCameraSource", lambda *a, **kw: calls.append((a, kw)) or GateCam())
    camera = make_camera_factory(Settings())(True)
    (args, kw), = calls
    assert args[:2] == (1280, 720) and args[4] is True and kw == {"encoder": False}
    camera.close()


def test_the_test_camera_waits_for_a_camera_still_held_elsewhere(monkeypatch):
    import threading

    import sentryzero.picamera as picamera

    monkeypatch.setattr(picamera, "PiCameraSource", lambda *a, **kw: GateCam())
    open_camera = make_camera_factory(Settings())
    first = open_camera(False)
    got = []
    t = threading.Thread(target=lambda: got.append(open_camera(False)))
    t.start()
    t.join(0.3)
    assert got == []                               # a cancelled load still holds the camera: wait
    first.close()
    t.join(2)
    assert len(got) == 1
    got[0].close()


def test_detector_factory_uses_the_person_check_set_in_setup(tmp_path, monkeypatch):
    import sentryzero.person as person

    monkeypatch.setattr(person, "ensure_model", lambda path: path)
    monkeypatch.setattr(person, "NanoDetPersonDetector", lambda model, confidence: confidence)
    ui_store = UiSettingsStore(tmp_path / "ui.json")
    open_detector = make_detector_factory(Settings(), ui_store)
    assert open_detector() == 0.5
    ui_store.save(UiSettings(person_pct=70))
    assert open_detector() == 0.7


def test_cctv_listens_for_the_phone_only_with_a_bot_token(tmp_path):
    from sentryzero.bot import BotPoller
    from sentryzero.state import State, StateStore
    from sentryzero.ui.app import make_cctv

    settings = Settings(state_path=tmp_path / "state.json")
    store = StateStore(settings.state_path)
    cctv = make_cctv(settings, store, UiSettingsStore(tmp_path / "ui.json"))
    assert cctv._make_off_poller(cctv.request) is None and not cctv.is_on
    store.save(State("1:A", [42]))
    assert isinstance(cctv._make_off_poller(cctv.request), BotPoller)


def test_show_now_draws_the_top_screen_at_once():
    shown_during_key = []

    def slow_key(event):
        app.ctx.show_now()                       # e.g. "FINISHING..." before switching CCTV off
        shown_during_key.append(len(app.display.frames))
        return EXIT

    app = app_with(FakeScreen(on_key=slow_key), [KeyEvent(keys.OK)])
    app.step()
    assert shown_during_key == [1]


def test_key_wait_never_delays_a_fast_screen():
    class Fast(FakeScreen):
        tick_interval_s = 1 / 15

    class Recorder(FakeKeyboard):
        def __init__(self):
            super().__init__()
            self.waits = []

        def poll(self, timeout_s):
            self.waits.append(timeout_s)
            return super().poll(timeout_s)

    clock = [0.0]
    kb = Recorder()
    app = App(fake_ctx(), Fast(), MemoryDisplay(), kb, status=lambda: None, clock=lambda: clock[0])
    clock[0] = 0.05                                # 50 ms since the last picture: 17 ms left
    app.step()
    assert kb.waits[-1] <= 1 / 15 - 0.05 + 1e-9


def _topic_screen(topic="keys"):
    s = FakeScreen("root")
    s.help_topic = topic
    s.keys_seen = []
    s.on_key_fn = lambda e: s.keys_seen.append(e.key) or STAY
    return s


def test_fn_h_opens_the_help_page_for_the_top_screen():
    from sentryzero.ui.screens.help import HelpPageScreen

    root = _topic_screen("keys")
    app = app_with(root, [KeyEvent(keys.HELP)])
    app.step()
    assert isinstance(app.top, HelpPageScreen) and app.top.title == "KEYS"
    assert root.keys_seen == []
    app.keyboard.events.append(KeyEvent(keys.ESC))
    app.step()
    assert app.top is root


def test_help_key_on_a_dark_screen_only_reaches_the_screen():
    root = _topic_screen("keys")
    root.wants_dark = True
    app = app_with(root, [KeyEvent(keys.HELP)])
    app.step()
    assert root.keys_seen == [keys.HELP] and app.stack == [root]


def test_screen_without_help_topic_gets_the_help_key():
    root = _topic_screen(None)
    app = app_with(root, [KeyEvent(keys.HELP)])
    app.step()
    assert root.keys_seen == [keys.HELP] and app.stack == [root]


def test_covered_screen_is_paused_and_resumed():
    calls = []
    other = FakeScreen("other")
    child = FakeScreen("child")
    root = FakeScreen("root", on_key=lambda e: push(child))
    root.pause = lambda: calls.append("pause")
    root.resume = lambda: calls.append("resume")
    app = app_with(root, [KeyEvent(keys.OK)])
    app.step()
    assert calls == ["pause"]
    child.on_key_fn = lambda e: replace(other)       # the child swaps itself: the root is still covered
    app.keyboard.events.append(KeyEvent(keys.OK))
    app.step()
    assert app.top is other and calls == ["pause"]
    other.on_key_fn = lambda e: POP
    app.keyboard.events.append(KeyEvent(keys.ESC))
    app.step()
    assert app.top is root and calls == ["pause", "resume"]


def _covered_ticks(flag):
    clock = [0.0]
    ticks = []
    child = FakeScreen("child")
    root = FakeScreen("root", on_key=lambda e: push(child))
    root.tick_when_covered = flag
    root.tick = lambda now: ticks.append(now) or False
    app = App(fake_ctx(), root, MemoryDisplay(), FakeKeyboard([KeyEvent(keys.OK)]), status=lambda: None,
              clock=lambda: clock[0])
    app.step()
    ticks.clear()
    for _ in range(3):
        clock[0] += 1.0
        app.step()
    return len(ticks)


def test_watch_keeps_ticking_under_help():
    assert _covered_ticks(True) == 3
    assert _covered_ticks(False) == 0


def test_a_covered_screen_error_is_only_logged():
    clock = [0.0]
    child = FakeScreen("child")
    root = FakeScreen("root", on_key=lambda e: push(child))
    root.tick_when_covered = True

    def boom(now):
        raise RuntimeError("x")
    root.tick = boom
    app = App(fake_ctx(), root, MemoryDisplay(), FakeKeyboard([KeyEvent(keys.OK)]), status=lambda: None,
              clock=lambda: clock[0])
    app.step()
    for _ in range(2):
        clock[0] += 1.0
        app.step()
    assert app.top is child and app.toast == ""


# --- fn+J screenshots ---

def _shot_app(tmp_path, root=None, shot_dir=None, events=None, monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr("sentryzero.ui.app.time.strftime", lambda fmt: "20261129_120000")
    root = root or FakeScreen()
    if not hasattr(root, "keys_seen"):
        root.keys_seen = []
        root.on_key_fn = lambda e: root.keys_seen.append(e.key) or STAY
    return App(fake_ctx(), root, MemoryDisplay(), FakeKeyboard(list(events or [])), status=lambda: None,
               screenshot_dir=shot_dir if shot_dir is not None else tmp_path)


def _press_shot(app):
    app.keyboard.events.append(KeyEvent(keys.SCREENSHOT))
    app.step()


def test_screenshot_saves_the_shown_frame(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw

    class Known(FakeScreen):
        def render(self, status):
            img = Image.new("RGB", (320, 170), (10, 20, 30))
            ImageDraw.Draw(img).rectangle((5, 5, 50, 50), fill=(200, 100, 0))
            return img

    app = _shot_app(tmp_path, Known(), monkeypatch=monkeypatch)
    app.step()
    shown = app.display.frames[0]
    _press_shot(app)
    files = list(tmp_path.iterdir())
    assert [f.name for f in files] == ["sentryzero_20261129_120000.png"]
    saved = Image.open(files[0]).convert("RGB")
    assert saved.size == (320, 170)
    assert saved.tobytes() == shown.convert("RGB").tobytes()
    assert app.overlay == "SCREENSHOT SAVED"


def test_screenshot_key_never_reaches_the_screen(tmp_path, monkeypatch):
    root = FakeScreen()
    app = _shot_app(tmp_path, root, monkeypatch=monkeypatch)
    app.step()
    _press_shot(app)
    assert root.keys_seen == []


def test_two_screenshots_in_one_second_get_two_files(tmp_path, monkeypatch):
    app = _shot_app(tmp_path, monkeypatch=monkeypatch)
    app.step()
    _press_shot(app)
    _press_shot(app)
    assert sorted(f.name for f in tmp_path.iterdir()) == [
        "sentryzero_20261129_120000.png", "sentryzero_20261129_120000_2.png"]


def test_screenshot_creates_the_folder(tmp_path, monkeypatch):
    target = tmp_path / "a" / "b"
    app = _shot_app(tmp_path, shot_dir=target, monkeypatch=monkeypatch)
    app.step()
    _press_shot(app)
    assert (target / "sentryzero_20261129_120000.png").is_file()


def test_screenshot_on_a_dark_screen_only_reaches_the_screen(tmp_path, monkeypatch):
    root = FakeScreen()
    root.wants_dark = True
    app = _shot_app(tmp_path, root, monkeypatch=monkeypatch)
    app.step()
    _press_shot(app)
    assert list(tmp_path.iterdir()) == []
    assert root.keys_seen == [keys.SCREENSHOT]


def test_screenshot_failure_shows_a_note(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    app = _shot_app(tmp_path, shot_dir=blocker, monkeypatch=monkeypatch)
    app.step()
    _press_shot(app)
    assert app.overlay == "SCREENSHOT FAILED"
    assert app.step() is True


def test_screenshot_saved_is_a_centred_overlay(tmp_path, monkeypatch, drawn_texts):
    app = _shot_app(tmp_path, monkeypatch=monkeypatch)
    app.step()
    drawn_texts.clear()
    _press_shot(app)
    (note,) = [d for d in drawn_texts if d.text == "SCREENSHOT SAVED"]
    assert (note.anchor, note.x, note.y) == ("mm", 160, 85)


def test_screenshot_during_the_hint_is_clean(tmp_path, monkeypatch):
    from sentryzero.ui.screens.menu import MenuScreen

    now = [10.0]
    monkeypatch.setattr("sentryzero.ui.app.time.strftime", lambda fmt: "20261129_120000")
    ctx = fake_ctx(tmp_path / "ctx", clock=lambda: now[0])
    app = App(ctx, MenuScreen(), MemoryDisplay(), FakeKeyboard([]), status=lambda: None,
              clock=lambda: now[0], screenshot_dir=tmp_path / "shots")
    clean = app.top.render(None).convert("RGB").tobytes()
    app.keyboard.events.append(KeyEvent(keys.ESC))
    app.step()
    assert app.display.frames[-1].convert("RGB").tobytes() != clean      # darkened with the hint
    _press_shot(app)
    (png,) = (tmp_path / "shots").iterdir()
    assert Image.open(png).convert("RGB").tobytes() == clean


def test_second_screenshot_has_no_panel(tmp_path, monkeypatch):
    app = _shot_app(tmp_path, monkeypatch=monkeypatch)
    app.step()
    clean = app.display.frames[0].convert("RGB").tobytes()
    _press_shot(app)
    _press_shot(app)
    assert len(list(tmp_path.iterdir())) == 2
    for f in tmp_path.iterdir():
        assert Image.open(f).convert("RGB").tobytes() == clean


def test_screenshot_note_goes_away_after_3_seconds(tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("sentryzero.ui.app.time.strftime", lambda fmt: "20261129_120000")
    app = App(fake_ctx(), FakeScreen(), MemoryDisplay(), FakeKeyboard([]), status=lambda: None,
              clock=lambda: now[0], screenshot_dir=tmp_path)
    app.step()
    _press_shot(app)
    assert app.overlay
    now[0] = 3.5
    app.step()
    assert app.overlay == "" and len(app.display.frames) == 3


def test_a_second_screenshot_has_no_toast_pixels(tmp_path, monkeypatch):
    app = _shot_app(tmp_path, monkeypatch=monkeypatch)
    app.step()
    clean = app.display.frames[0].convert("RGB").tobytes()
    _press_shot(app)
    _press_shot(app)
    assert app.display.frames[-1].convert("RGB").tobytes() != clean   # the toast is on screen
    for f in tmp_path.iterdir():
        assert Image.open(f).convert("RGB").tobytes() == clean


def _run_with_handlers(monkeypatch, root, **kwargs):
    import signal

    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))
    app = App(fake_ctx(), root, MemoryDisplay(), FakeKeyboard([]), status=lambda: None, **kwargs)
    app.step()
    real_step = app.step
    monkeypatch.setattr(app, "step", lambda: False)
    app.run()
    monkeypatch.setattr(app, "step", real_step)
    return app, handlers


def test_stop_signal_arms_the_watchdog_once(monkeypatch):
    import signal

    from sentryzero.ui.app import STOP_WATCHDOG_S

    calls = []
    app, handlers = _run_with_handlers(monkeypatch, FakeScreen(), arm_watchdog=calls.append)
    handlers[signal.SIGTERM](signal.SIGTERM, None)
    handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert calls == [2.0] and STOP_WATCHDOG_S == 2.0


def test_normal_exit_does_not_arm_the_watchdog():
    calls = []
    child = FakeScreen("child", on_key=lambda e: EXIT)
    app = App(fake_ctx(), child, MemoryDisplay(), FakeKeyboard([KeyEvent(keys.ESC)]),
              status=lambda: None, arm_watchdog=calls.append)
    app.run()
    assert calls == []


def test_stop_logs_timings(caplog):
    import logging

    root = FakeScreen("root", on_key=lambda e: EXIT)
    app = App(fake_ctx(), root, MemoryDisplay(), FakeKeyboard([KeyEvent(keys.OK)]), status=lambda: None)
    with caplog.at_level(logging.INFO, logger="sentryzero.ui.app"):
        app.run()
    text = caplog.text
    assert "Stopped FakeScreen in " in text and "Screens stopped in " in text


def test_stop_signal_is_logged(monkeypatch, caplog):
    import logging
    import signal

    app, handlers = _run_with_handlers(monkeypatch, FakeScreen(), arm_watchdog=lambda s: None)
    handlers[signal.SIGTERM](signal.SIGTERM, None)
    with caplog.at_level(logging.INFO, logger="sentryzero.ui.app"):
        app.step()
    assert "Stop signal SIGTERM received" in caplog.text


def test_exit_names_live_non_daemon_threads():
    import threading

    from sentryzero.ui.app import exit_note

    class T:
        def __init__(self, name, daemon):
            self.name, self.daemon = name, daemon

        def is_alive(self):
            return True

    main = threading.main_thread()
    threads = [main, T("poller", False), T("helper", True), T("uploader", False)]
    assert exit_note(threads) == "Exiting; still running: poller, uploader"
    assert exit_note([main, T("helper", True)]) == "Exiting; still running: nothing"


# ---- the CLOSING... panel while the app stops ----

class _LoggingDisplay(MemoryDisplay):
    """A MemoryDisplay that also keeps the order of its calls; `fail_show` makes show() raise."""

    def __init__(self, events):
        super().__init__()
        self.events = events
        self.fail_show = False

    def show(self, img):
        if self.fail_show:
            raise OSError("screen gone")
        self.events.append("show")
        super().show(img)

    def set_backlight(self, on):
        self.events.append(("backlight", on))
        return super().set_backlight(on)


class _OrderScreen(FakeScreen):
    def __init__(self, events, **kwargs):
        super().__init__(**kwargs)
        self.events = events

    def stop(self, fast):
        self.events.append("stop")
        super().stop(fast)


def _closing_app(root=None, events=None, keyboard_events=()):
    events = [] if events is None else events
    root = root or _OrderScreen(events)
    display = _LoggingDisplay(events)
    return App(fake_ctx(), root, display, FakeKeyboard(list(keyboard_events)), status=lambda: None), events


def test_stop_shows_closing_panel_first(drawn_texts):
    app, events = _closing_app()
    app.step()
    shown_before = len(app.display.frames)
    clean = app.display.frames[-1].convert("RGB").tobytes()
    drawn_texts.clear()
    app.request_stop(fast=True)
    assert app.step() is False
    (note,) = [d for d in drawn_texts if d.text == CLOSING_TEXT]
    assert (note.anchor, note.x, note.y, note.size) == ("mm", 160, 85, 12)
    assert len(app.display.frames) == shown_before + 1
    assert app.display.frames[-1].convert("RGB").tobytes() != clean
    assert events.index("stop") > len(events) - 1 - events[::-1].index("show")   # the last show is before stop
    assert events.count("show") == 2


def test_exit_soft_key_also_shows_closing(drawn_texts):
    events = []
    child = _OrderScreen(events, on_key=lambda e: EXIT)
    app, _ = _closing_app(root=child, events=events, keyboard_events=[KeyEvent(keys.ESC)])
    app.step()      # first frame, then the key ends the app in the same pass
    assert any(d.text == CLOSING_TEXT for d in drawn_texts)
    assert events.index("stop") > events.index("show")
    assert child.stopped == [False]


def test_closing_panel_lights_a_dark_screen():
    events = []
    root = _OrderScreen(events)
    app, _ = _closing_app(root=root, events=events)
    app.step()
    root.wants_dark = True
    app.step()
    assert app.display.backlight is False
    events.clear()
    app.request_stop(fast=True)
    app.step()
    assert events[:2] == [("backlight", True), "show"]


def test_closing_panel_shows_before_any_frame_was_drawn(drawn_texts):
    app, events = _closing_app()
    app.request_stop(fast=True)
    assert app.step() is False
    assert any(d.text == CLOSING_TEXT for d in drawn_texts)


def test_closing_panel_failure_does_not_block_the_stop(monkeypatch):
    import signal

    monkeypatch.setattr(signal, "signal", lambda signum, handler: None)
    events = []
    root = _OrderScreen(events)
    app, _ = _closing_app(root=root, events=events)
    app.step()
    app.display.fail_show = True
    app.request_stop(fast=True, code=3)
    assert app.run() == 3
    assert root.stopped == [True]


def test_closing_panel_never_replaces_the_clean_screenshot_frame():
    app, _ = _closing_app()
    app.step()
    clean = app._last_frame.convert("RGB").tobytes()
    app.request_stop(fast=True)
    app.step()
    assert app._last_frame.convert("RGB").tobytes() == clean


def test_closing_text_follows_text_rules(drawn_texts):
    from text_rules import assert_text_rules

    app, _ = _closing_app()
    app.step()
    drawn_texts.clear()
    app.request_stop(fast=True)
    app.step()
    assert CLOSING_TEXT == "CLOSING..." and CLOSING_TEXT.isascii()
    assert_text_rules(list(drawn_texts))
