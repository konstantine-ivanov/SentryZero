import errno
import subprocess
import sys

import numpy as np
from ui_fakes import fake_ctx

from sentryzero.service import ServiceStatus
from sentryzero.ui import keys
from sentryzero.ui.keys import KeyEvent
from sentryzero.ui.screen import POP
from sentryzero.ui.screens.cctv import CctvScreen, TelegramProblemScreen
from sentryzero.ui.screens.telegram_setup import TelegramScreen

PROBLEM_STATES = ("NOT_SET", "NO_CHAT", "REJECTED")


def K(k):
    return KeyEvent(k)


class Ctl:
    def __init__(self):
        self.calls, self.is_on, self.record_only, self.hung, self.req = [], False, False, False, []
        self.starting, self.start_error = False, None

    def take_start_error(self):
        err, self.start_error = self.start_error, None
        return err

    def open(self):
        self.calls.append("open")

    def close(self, fast):
        self.calls.append(("close", fast))
        self.is_on = False

    def switch_on(self, record_only=False):
        self.calls.append(("on", record_only))
        self.is_on = True
        self.record_only = record_only

    def switch_off(self, fast=False):
        self.calls.append(("off", fast))
        self.is_on = False

    def status(self):
        return None

    def latest_frame(self):
        return None

    def photo(self):
        return False

    def take_requests(self):
        r, self.req = self.req, []
        return r


def screen(tmp_path, health="OK"):
    ctx = fake_ctx(tmp_path, health=health, cctv=Ctl())
    s = CctvScreen()
    s.enter(ctx)
    return s, ctx


def test_opens_off_and_listens(tmp_path):
    s, ctx = screen(tmp_path)
    assert ctx.cctv.calls == ["open"] and not ctx.cctv.is_on
    s.render(None)


def test_on_with_working_telegram_switches_on(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    assert ctx.cctv.calls[-1] == ("on", False)


def test_on_without_telegram_asks_first(tmp_path):
    s, ctx = screen(tmp_path, health="NOT_SET")
    nav = s.on_key(K(keys.SOFT1))
    assert isinstance(nav.screen, TelegramProblemScreen) and ctx.cctv.calls == ["open"]


def test_record_only_from_the_problem_screen(tmp_path):
    ctx = fake_ctx(tmp_path, health="NOT_SET", cctv=Ctl())
    p = TelegramProblemScreen("NOT_SET")
    p.enter(ctx)
    assert p.on_key(K(keys.SOFT2)) == POP and ctx.cctv.calls[-1] == ("on", True)


def test_phone_requests_run_on_tick(tmp_path):
    s, ctx = screen(tmp_path)
    ctx.cctv.req = ["on"]
    s.tick(1.0)
    assert ctx.cctv.is_on


def test_goes_dark_only_while_on(tmp_path):
    s, ctx = screen(tmp_path)
    s.tick(100.0)
    assert not s.wants_dark
    s.on_key(K(keys.SOFT1))
    s.tick(101.0)
    s.tick(112.0)
    assert s.wants_dark
    s.on_key(K(keys.SOFT5))                    # waking key: not acted on
    assert ctx.cctv.is_on and not s.wants_dark


def test_back_switches_off_and_app_stop_is_fast(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    assert s.on_key(K(keys.ESC)) == POP and ctx.cctv.calls[-1] == ("close", False)
    s2, ctx2 = screen(tmp_path)
    s2.stop(fast=True)
    assert ctx2.cctv.calls[-1] == ("close", True)


# -- beyond the plan's tests ----------------------------------------------------------------

def test_off_shows_finishing_before_it_waits(tmp_path):
    s, ctx = screen(tmp_path)
    shown = []
    ctx.show_now = lambda: shown.append((s.finishing, list(ctx.cctv.calls)))
    s.on_key(K(keys.SOFT1))
    s.on_key(K(keys.SOFT1))                    # OFF
    assert shown == [(True, ["open", ("on", False)])] and ctx.cctv.calls[-1] == ("off", False)
    assert not s.finishing


def test_phone_off_request_switches_off(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    ctx.cctv.req = ["off"]
    s.tick(1.0)
    assert not ctx.cctv.is_on and ctx.cctv.calls[-1] == ("off", False)


def test_view_and_photo_work_only_while_on(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT2))
    s.on_key(K(keys.SOFT3))
    assert not s.viewing and s.message == ""
    s.on_key(K(keys.SOFT1))
    ctx.cctv.latest_frame = lambda: np.full((360, 640, 3), 200, np.uint8)
    ctx.cctv.photo = lambda: True
    s.on_key(K(keys.SOFT3))
    assert s.message == "PHOTO SENT"
    s.tick(10.0)
    s.on_key(K(keys.SOFT2))
    assert s.viewing and s.tick_interval_s == 0.2
    assert s.render(None).getpixel((160, 100)) == (200, 200, 200)    # the picture is in the middle
    s.tick(15.0)
    assert s.viewing
    s.tick(20.5)                               # 10 s later the view ends by itself
    assert not s.viewing and s.tick_interval_s == 1.0


def test_any_key_ends_the_view(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    s.on_key(K(keys.SOFT2))
    assert s.on_key(K(keys.ESC)) != POP and not s.viewing and ctx.cctv.is_on


def test_on_screen_lines_while_on(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    ctx.cctv.status = lambda: ServiceStatus(True, ("14:33:05", "person"), 6, 2)
    s.tick(1.0)
    s.tick(3.0)
    assert s.lines() == ["● WATCHING · MOTION", "TELEGRAM OK", "LAST: 14:33 PERSON", "TODAY 6 CLIPS · 2 ALERTS",
                         "SCREEN OFF IN 8 S"]
    ctx.cctv.record_only = True
    assert s.lines()[:2] == ["● RECORDING · MOTION", "NO ALERTS"]
    s.render(None)


def test_person_mode_lines(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    last = ("14:05:10", "person")
    ctx.cctv.status = lambda: ServiceStatus(True, last, 6, 2, person_mode=True, stay_min=None)
    s.tick(1.0)
    assert s.lines()[0] == "● WATCHING · PEOPLE" and s.lines()[2] == "LAST: 14:05 PERSON"
    s.render(None)
    ctx.cctv.status = lambda: ServiceStatus(True, last, 6, 2, person_mode=True, stay_min=12)
    assert s.lines()[2] == "PERSON IN VIEW · 12 MIN"
    s.render(None)
    ctx.cctv.status = lambda: ServiceStatus(True, None, 6, 2, person_mode=True)
    assert s.lines()[2] == "LAST: NONE"
    ctx.cctv.status = lambda: ServiceStatus(True, last, 6, 2, person_mode=False)
    assert s.lines()[2] == "LAST: 14:05 PERSON"
    ctx.cctv.record_only = True
    ctx.cctv.status = lambda: ServiceStatus(True, last, 6, 2, person_mode=True)
    assert s.lines()[:3] == ["● RECORDING · PEOPLE", "NO ALERTS", "LAST: 14:05 PERSON"]
    s.render(None)


def test_off_screen_lines(tmp_path):
    s, _ = screen(tmp_path, health="OFFLINE")
    assert s.lines() == ["○ OFF", "PRESS ON TO WATCH", "OFFLINE", "WATCH MODE: MOTION"]


def test_a_busy_camera_keeps_cctv_off_with_a_note(tmp_path):
    s, ctx = screen(tmp_path)

    class Busy(Exception):
        busy = True

    def fail(record_only=False):
        raise Busy("camera busy")

    ctx.cctv.switch_on = fail
    s.on_key(K(keys.SOFT1))
    assert s.message == "CAMERA BUSY" and not ctx.cctv.is_on


def test_a_hung_camera_closes_the_app_after_3_s(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    ctx.cctv.hung = True
    s.tick(50.0)
    assert s.lines()[0] == "CAMERA STOPPED" and ctx.exits == []
    s.tick(53.0)
    assert ctx.exits == [1]
    s.tick(54.0)
    assert ctx.exits == [1]                    # only once


def test_problem_screen_titles_setup_and_back(tmp_path):
    titles = {"NOT_SET": "TELEGRAM NOT SET UP", "NO_CHAT": "NO PHONE PAIRED",
              "REJECTED": "TOKEN REJECTED"}
    for state, title in titles.items():
        ctx = fake_ctx(tmp_path, health=state, cctv=Ctl())
        p = TelegramProblemScreen(state)
        p.enter(ctx)
        assert p.title == title and p.render(None).size == (320, 170)
        nav = p.on_key(K(keys.SOFT1))
        assert nav.kind == "replace" and isinstance(nav.screen, TelegramScreen)
        assert p.on_key(K(keys.ESC)) == POP and ctx.cctv.calls == []


def test_cctv_screen_off_does_not_load_opencv():
    code = ("import sys; import sentryzero.ui.screens.cctv;"
            "print('cv2' in sys.modules, 'sentryzero.service' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False False"


def test_off_never_goes_dark_by_itself(tmp_path):
    s, _ = screen(tmp_path)
    s.tick(100.0)
    s.tick(200.0)
    assert not s.wants_dark


def test_view_uses_the_preview_speed(tmp_path):
    s, ctx = screen(tmp_path)
    ui = ctx.ui_store.load()
    ui.preview_fps = 15
    ctx.ui_store.save(ui)
    s.on_key(K(keys.SOFT1))
    s.on_key(K(keys.SOFT2))
    assert abs(s.tick_interval_s - 1 / 15) < 1e-9


# -- final review fixes ------------------------------------------------------------------------

def test_leaving_the_screen_any_way_switches_cctv_off(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    s.leave()                                  # e.g. the App went back after a screen error
    assert ctx.cctv.calls[-1] == ("close", False)


def test_telegram_line_is_rechecked_every_minute_while_awake(tmp_path):
    s, ctx = screen(tmp_path)
    assert ctx.health.refreshes == 1
    s.tick(0.0)
    s.tick(30.0)
    assert ctx.health.refreshes == 1
    s.tick(61.0)
    assert ctx.health.refreshes == 2
    s.wants_dark = True
    s.tick(200.0)
    assert ctx.health.refreshes == 2           # nobody sees a dark screen: no network check


def test_holding_esc_while_on_ends_the_app_within_the_sigterm_budget(tmp_path):
    import threading
    import time

    from ui_fakes import FakeKeyboard, FakeScreen

    from sentryzero.cctv_controller import CctvController
    from sentryzero.ui.app import App
    from sentryzero.ui.display import MemoryDisplay
    from sentryzero.ui.screen import push

    class SlowStop:
        """Stops in 10 s (a clip uploading) unless hurried."""
        def __init__(self):
            self.asked, self.hurried = threading.Event(), False

        def run(self):
            self.asked.wait(5)
            for _ in range(100):
                if self.hurried:
                    return 0
                time.sleep(0.1)
            return 0

        def request_stop(self, fast=False):
            self.hurried = self.hurried or fast
            self.asked.set()

        def hurry(self):
            self.hurried = True

        def status(self):
            return None

    ctx = fake_ctx(tmp_path, cctv=CctvController(lambda r, e: SlowStop(), lambda request: None))
    app = App(ctx, FakeScreen("menu"), MemoryDisplay(), FakeKeyboard(), status=lambda: None)
    app._apply(push(CctvScreen()))
    app.top.on_key(K(keys.SOFT1))              # ON
    app.keyboard.events = [K(keys.ESC)]        # the press of a held ESC
    threading.Timer(0.5, lambda: app.request_stop(fast=True)).start()   # then the launcher sends SIGTERM
    started = time.monotonic()
    while app.step():
        pass
    assert time.monotonic() - started < 0.5 + 2.5


def test_view_shows_a_back_button_and_back_returns_to_cctv(tmp_path):
    from sentryzero.ui import theme

    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    ctx.cctv.latest_frame = lambda: np.full((360, 640, 3), 200, np.uint8)
    s.on_key(K(keys.SOFT2))
    img = s.render(None)
    assert img.getpixel((theme.SOFTKEY_X[4], theme.H - 2)) == theme.ORANGE      # BACK over key 8
    assert img.getpixel((theme.SOFTKEY_X[0], theme.H - 2)) == theme.BG          # no other buttons
    assert s.on_key(K(keys.SOFT5)) != POP and not s.viewing and ctx.cctv.is_on  # back to CCTV, still ON


def test_starting_shows_the_moving_sign_and_waits_for_keys(tmp_path):
    s, ctx = screen(tmp_path)
    ctx.cctv.starting = True
    assert s.lines()[0] == "STARTING..."
    s.tick(1.0)
    assert s.tick_interval_s == 0.2
    s.render(None)
    s.on_key(K(keys.SOFT1))                       # ignored while starting
    assert ctx.cctv.calls == ["open"]


def test_a_failed_start_shows_a_plain_note(tmp_path):
    s, ctx = screen(tmp_path)
    try:
        try:
            raise OSError(errno.ENOMEM, "Cannot allocate memory")
        except OSError as inner:
            raise RuntimeError("couldn't start") from inner
    except RuntimeError as exc:
        ctx.cctv.start_error = exc
    s.tick(1.0)
    assert s.message == "CAMERA MEMORY FULL"


def test_back_while_starting_shows_finishing_first(tmp_path):
    s, ctx = screen(tmp_path)
    ctx.cctv.starting = True
    shown = []
    ctx.show_now = lambda: shown.append(s.lines()[0])
    assert s.on_key(K(keys.ESC)) == POP
    assert shown == ["FINISHING..."] and ctx.cctv.calls[-1] == ("close", False)


def test_phone_off_while_starting_switches_off(tmp_path):
    s, ctx = screen(tmp_path)
    ctx.cctv.starting = True
    ctx.cctv.req = ["off"]
    s.tick(1.0)
    assert ctx.cctv.calls[-1] == ("off", False)


def test_the_starting_bar_moves_from_the_first_frame(tmp_path):
    s, ctx = screen(tmp_path)
    ctx.cctv.switch_on = lambda record_only=False: setattr(ctx.cctv, "starting", True)
    s.on_key(K(keys.SOFT1))
    s.render(None)
    assert s.tick_interval_s == 0.2


def test_muted_shows_muted_until_instead_of_telegram(tmp_path):
    import time
    from datetime import datetime

    s, ctx = screen(tmp_path)
    until = time.time() + 3600
    ctx.store.update(lambda st: setattr(st, "muted_until", until))
    hm = datetime.fromtimestamp(until).strftime("%H:%M")
    assert s.lines() == ["○ OFF", "PRESS ON TO WATCH", f"MUTED UNTIL {hm}", "WATCH MODE: MOTION"]
    s.on_key(K(keys.SOFT1))
    ctx.cctv.status = lambda: ServiceStatus(True, None, 0, 0, muted_until="15:45")
    assert s.lines()[:2] == ["● WATCHING · MOTION", "MUTED UNTIL 15:45"]
    ctx.cctv.status = lambda: ServiceStatus(True, None, 0, 0)
    assert s.lines()[1] == "TELEGRAM OK"
    s.render(None)


def test_a_telegram_problem_shows_instead_of_muted_until(tmp_path):
    import time

    from sentryzero.telegram_health import TelegramHealth

    for state, line in [("OFFLINE", "OFFLINE"), ("REJECTED", "TELEGRAM REJECTED THE TOKEN"),
                        ("NO_CHAT", "NO PHONE PAIRED"), ("NOT_SET", "TELEGRAM NOT SET UP")]:
        s, ctx = screen(tmp_path, health=state)
        ctx.store.update(lambda st: setattr(st, "muted_until", time.time() + 3600))
        assert s.lines()[:3] == ["○ OFF", "PRESS ON TO WATCH", line]
        ctx.cctv.is_on = True
        ctx.cctv.status = lambda: ServiceStatus(True, None, 0, 0, muted_until="15:45")
        assert s.lines()[:2] == ["● WATCHING · MOTION", line]
        ctx.health.health = TelegramHealth("OK", "CamBot")              # the problem is gone: the mute shows
        assert s.lines()[:2] == ["● WATCHING · MOTION", "MUTED UNTIL 15:45"]


def test_returning_from_help_restarts_the_screen_off_timer(tmp_path):
    s, ctx = screen(tmp_path)
    s.tick(0.0)
    s.on_key(K(keys.SOFT1))                    # WATCH ON
    for t in range(1, 10):
        s.tick(float(t))
    assert not s.wants_dark
    s.resume()
    s.tick(12.0)
    assert not s.wants_dark
    s.tick(21.0)
    assert not s.wants_dark
    s.tick(22.0)
    assert s.wants_dark


# -- Plan 4a: START WATCH ------------------------------------------------------------------------------

def test_title_is_start_watch(tmp_path):
    s, _ = screen(tmp_path)
    assert s.title == "START WATCH"


def test_start_note_says_watching():
    from sentryzero.ui.screens.cctv import start_note

    assert start_note(RuntimeError("model download failed")) == "WATCHING DIDN'T START"


def test_off_lines_show_the_watch_mode(tmp_path):
    s, ctx = screen(tmp_path)
    assert s.lines()[-1] == "WATCH MODE: MOTION"
    ui = ctx.ui_store.load()
    ui.record_on = "PERSON"
    ctx.ui_store.save(ui)
    assert s.lines()[-1] == "WATCH MODE: PEOPLE"


def test_on_lines_motion_and_people(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    ctx.cctv.status = lambda: ServiceStatus(True, ("14:05:10", "person"), 6, 2)
    s.tick(1.0)
    s.tick(3.0)
    assert s.lines()[0] == "● WATCHING · MOTION"
    ctx.cctv.status = lambda: ServiceStatus(True, ("14:05:10", "person"), 6, 2, person_mode=True)
    assert s.lines() == ["● WATCHING · PEOPLE", "TELEGRAM OK", "LAST: 14:05 PERSON", "TODAY 6 CLIPS · 2 ALERTS",
                         "SCREEN OFF IN 8 S"]
    ctx.cctv.status = lambda: ServiceStatus(True, ("14:05:10", "person"), 6, 2, person_mode=True, stay_min=12)
    assert s.lines()[2] == "PERSON IN VIEW · 12 MIN"
    ctx.cctv.record_only = True
    assert s.lines()[:2] == ["● RECORDING · PEOPLE", "NO ALERTS"]


def test_view_shows_the_whole_picture_with_side_bars(tmp_path):
    from sentryzero.ui import theme

    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    ctx.cctv.latest_frame = lambda: np.full((720, 1280, 3), 200, np.uint8)
    s.on_key(K(keys.SOFT2))
    img = s.render(None)
    assert img.getpixel((25, 80)) == theme.BG and img.getpixel((295, 80)) == theme.BG
    for point in ((160, 80), (160, 21), (160, 142)):
        assert img.getpixel(point) == (200, 200, 200)


def test_problem_screen_keys_and_titles(tmp_path, drawn_texts):
    ctx = fake_ctx(tmp_path, health="REJECTED", cctv=Ctl())
    p = TelegramProblemScreen("REJECTED")
    p.enter(ctx)
    drawn_texts.clear()
    p.render(None)
    shown = {d.text for d in drawn_texts}
    assert {"SETUP", "REC ONLY", "BACK"} <= shown
    assert p.title == "TOKEN REJECTED"


def test_watch_follows_text_rules(tmp_path, drawn_texts):
    from text_rules import assert_text_rules

    def check(s):
        drawn_texts.clear()
        s.render(None)
        assert_text_rules(drawn_texts)

    last = ("14:05:10", "person")
    for health in ("OK", "OFFLINE", "CHECKING", "NOT_SET", "NO_CHAT", "REJECTED"):
        s, ctx = screen(tmp_path / health, health=health)
        check(s)
        s.message = "PHOTO SENT"
        check(s)
    s, ctx = screen(tmp_path / "on")
    s.on_key(K(keys.SOFT1))
    s.tick(1.0)
    for status in (ServiceStatus(True, last, 6, 2), ServiceStatus(True, None, 0, 0),
                   ServiceStatus(True, last, 6, 2, person_mode=True),
                   ServiceStatus(True, last, 6, 2, person_mode=True, stay_min=120),
                   ServiceStatus(True, last, 6, 2, muted_until="15:45")):
        ctx.cctv.status = lambda status=status: status
        check(s)
        s.message = "PHOTO SENT"
        check(s)
        s.message = ""
    ctx.cctv.record_only = True
    check(s)
    ctx.cctv.record_only = False
    s.finishing = True
    check(s)
    s.finishing = False
    for frame in (None, np.full((720, 1280, 3), 200, np.uint8)):
        ctx.cctv.latest_frame = lambda frame=frame: frame
        s.viewing = True
        check(s)
        s.message = "PHOTO SENT"
        check(s)
        s.message = ""
    s.viewing = False
    ctx.cctv.starting = True
    check(s)
    ctx.cctv.starting = False
    ctx.cctv.hung = True
    check(s)
    for state in PROBLEM_STATES:
        for message in ("", "CAMERA BUSY"):
            ctx2 = fake_ctx(tmp_path / f"p{state}", health=state, cctv=Ctl())
            p = TelegramProblemScreen(state)
            p.enter(ctx2)
            p.message = message
            check(p)


def test_watch_line_colours(tmp_path, drawn_texts):
    from sentryzero.ui import theme

    def fills():
        drawn_texts.clear()
        s.render(None)
        return {d.text: d.fill for d in drawn_texts}

    s, ctx = screen(tmp_path)
    off = fills()
    assert all(off[t] == theme.DIM for t in ("PRESS ON TO WATCH", "TELEGRAM OK", "WATCH MODE: MOTION"))
    s.on_key(K(keys.SOFT1))
    last = ("14:05:10", "person")
    ctx.cctv.status = lambda: ServiceStatus(True, last, 6, 2, person_mode=True)
    s.tick(1.0)
    on = fills()
    assert on["LAST: 14:05 PERSON"] == theme.FG
    assert on["TELEGRAM OK"] == theme.DIM and on["TODAY 6 CLIPS · 2 ALERTS"] == theme.DIM
    assert on["SCREEN OFF IN 10 S"] == theme.FAINT
    ctx.cctv.status = lambda: ServiceStatus(True, last, 6, 2, person_mode=True, stay_min=3)
    assert fills()["PERSON IN VIEW · 3 MIN"] == theme.FG


# -- WATCH under a help page (the real App and the real CctvScreen) ----------------------------------------------
def _watch_app(tmp_path):
    from ui_fakes import FakeKeyboard

    from sentryzero.ui.app import App
    from sentryzero.ui.display import MemoryDisplay

    clock = [0.0]
    ctx = fake_ctx(tmp_path, cctv=Ctl(), clock=lambda: clock[0])
    kb = FakeKeyboard([KeyEvent(keys.SOFT1)])
    watch = CctvScreen()
    app = App(ctx, watch, MemoryDisplay(), kb, status=lambda: None, clock=lambda: clock[0])
    app.step()
    assert ctx.cctv.is_on

    def press(key):
        kb.events.append(KeyEvent(key))
        clock[0] += 0.1
        app.step()

    def run(seconds):
        for _ in range(seconds):
            clock[0] += 1.0
            app.step()
    return app, watch, ctx, clock, press, run


def test_help_over_watch_closes_itself_after_a_minute_without_a_key(tmp_path):
    from sentryzero.ui.screens.help import HelpPageScreen

    app, watch, ctx, clock, press, run = _watch_app(tmp_path)
    press(keys.HELP)
    assert isinstance(app.top, HelpPageScreen)
    run(58)                                    # about +59 s since the key
    assert isinstance(app.top, HelpPageScreen)
    run(3)                                     # about +61 s
    assert app.top is watch and not watch.wants_dark
    run(ctx.ui_store.load().screen_off_s + 2)
    assert watch.wants_dark


def test_a_key_on_the_help_page_restarts_the_minute(tmp_path):
    from sentryzero.ui.screens.help import HelpPageScreen

    app, watch, ctx, clock, press, run = _watch_app(tmp_path)
    press(keys.HELP)
    run(50)
    press(keys.DOWN)                           # a key on the help page, +50 s
    run(49)                                    # +99 s since the start
    assert isinstance(app.top, HelpPageScreen)
    run(12)                                    # past 60 s after that key
    assert app.top is watch


def test_help_over_the_menu_never_closes_itself(tmp_path):
    from ui_fakes import FakeKeyboard

    from sentryzero.ui.app import App
    from sentryzero.ui.display import MemoryDisplay
    from sentryzero.ui.screens.help import HelpPageScreen
    from sentryzero.ui.screens.menu import MenuScreen

    clock = [0.0]
    kb = FakeKeyboard([KeyEvent(keys.HELP)])
    app = App(fake_ctx(tmp_path, cctv=Ctl(), clock=lambda: clock[0]), MenuScreen(), MemoryDisplay(), kb,
              status=lambda: None, clock=lambda: clock[0])
    app.step()
    assert isinstance(app.top, HelpPageScreen)
    for _ in range(120):
        clock[0] += 1.0
        app.step()
    assert isinstance(app.top, HelpPageScreen)


def test_watch_obeys_the_phone_under_help(tmp_path):
    from sentryzero.ui.screens.help import HelpPageScreen

    app, watch, ctx, clock, press, run = _watch_app(tmp_path)
    press(keys.HELP)
    ctx.cctv.req = ["off"]
    run(2)
    assert not ctx.cctv.is_on and isinstance(app.top, HelpPageScreen)
    ctx.cctv.req = ["on"]
    run(2)
    assert ctx.cctv.is_on and isinstance(app.top, HelpPageScreen)


def test_problem_screen_help_is_getting_started():
    assert TelegramProblemScreen.help_topic == "start"


def test_today_line_uses_singular_for_one(tmp_path):
    s, ctx = screen(tmp_path)
    s.on_key(K(keys.SOFT1))
    for clips, alerts, want in ((1, 1, "TODAY 1 CLIP · 1 ALERT"), (2, 2, "TODAY 2 CLIPS · 2 ALERTS"),
                                (0, 0, "TODAY 0 CLIPS · 0 ALERTS")):
        ctx.cctv.status = lambda c=clips, a=alerts: ServiceStatus(True, ("14:33:05", "person"), c, a)
        s.tick(1.0)
        s.tick(3.0)
        assert want in s.lines()
        s.render(None)
