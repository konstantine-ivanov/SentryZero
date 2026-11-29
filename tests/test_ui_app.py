from ui_fakes import FakeKeyboard, FakeScreen, fake_ctx

from sentryzero.settings import Settings
from sentryzero.ui import keys
from sentryzero.ui.app import FAST_STOP_S, App, make_camera_factory, make_detector_factory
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
