import subprocess
import sys
from datetime import datetime

from sentryzero import cctv_controller
from sentryzero.bot import CommandRouter
from sentryzero.cctv_controller import AppBotActions, CctvController
from sentryzero.pairing import PairingCodes
from sentryzero.settings import Settings
from sentryzero.state import State, StateStore
from sentryzero.status_report import DeviceFacts
from sentryzero.sysinfo import WifiInfo


class Svc:
    def __init__(self):
        self.stopped, self.ran = [], False

    def run(self):
        self.ran = True
        return 0

    def request_stop(self, fast=False):
        self.stopped.append(fast)

    def hurry(self):
        pass

    def discard(self):
        self.discarded = True

    def status(self):
        return None

    def latest_frame(self):
        return None

    def send_photo(self):
        return False

    def status_text(self):
        return "Armed: yes"

    def mute(self, minutes):
        return f"service muted {minutes}"

    def unmute(self):
        return "service unmuted"


class Poller:
    def __init__(self):
        self.started = self.stopped = 0
        self.skipped = False
        self.offset = 5

    def skip_pending(self):
        self.skipped = True

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


def controller():
    svcs, poller = [], Poller()
    c = CctvController(lambda record_only, exit_fn: svcs.append(Svc()) or svcs[-1],
                       lambda request: poller, threaded=False)
    return c, svcs, poller


def test_open_starts_listening_after_dropping_old_commands():
    c, _, poller = controller()
    c.open()
    assert poller.skipped and poller.started == 1 and not c.is_on


def test_on_off_cycle_runs_one_service_each_time():
    c, svcs, poller = controller()
    c.open()
    c.switch_on()
    c.switch_off()
    c.switch_on(record_only=True)
    assert len(svcs) == 2 and svcs[0].stopped == [False] and c.record_only and c.is_on


def test_close_is_fast_when_asked():
    c, svcs, _ = controller()
    c.open()
    c.switch_on()
    c.close(fast=True)
    assert svcs[0].stopped == [True] and not c.is_on


def test_bot_commands_become_requests_for_the_main_thread():
    c, _, _ = controller()
    a = AppBotActions(c, store=None)
    a.arm()
    a.disarm()
    assert c.take_requests() == ["on", "off"] and c.take_requests() == []


# -- beyond the plan's tests ----------------------------------------------------------------

def test_on_stops_listening_and_hands_over_the_offset():
    c, _, poller = controller()
    c.open()
    c.switch_on()
    assert poller.stopped == 1 and c.bot_offset == 5      # the ON service's poller continues from here
    c.switch_off()
    assert poller.started == 2                            # OFF: listening again


def test_close_stops_listening_and_does_not_restart_it():
    c, _, poller = controller()
    c.open()
    c.switch_on()
    c.close(fast=False)
    assert poller.started == 1 and poller.stopped == 1


def test_a_hung_camera_is_reported_through_exit_fn():
    exit_fns = []
    c = CctvController(lambda record_only, exit_fn: exit_fns.append(exit_fn) or Svc(),
                       lambda request: None, threaded=False)
    c.switch_on()
    exit_fns[0](1)
    assert c.hung


def test_a_service_that_ends_by_itself_asks_to_switch_off():
    class Failing(Svc):
        def run(self):
            return 1                                       # e.g. the camera stopped delivering frames

    c = CctvController(lambda record_only, exit_fn: Failing(), lambda request: None, threaded=True)
    c.switch_on()
    c._thread.join(2)
    assert c.take_requests() == ["off"]


def test_a_service_that_fails_to_start_leaves_cctv_off_and_listening():
    poller = Poller()

    def broken(record_only, exit_fn):
        raise RuntimeError("camera busy")

    c = CctvController(broken, lambda request: poller, threaded=False)
    c.open()
    try:
        c.switch_on()
    except RuntimeError:
        pass
    assert not c.is_on and poller.started == 2


def test_phone_status_and_snap_while_off(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("1:A", [42]))
    c, _, _ = controller()
    router = CommandRouter(PairingCodes(), AppBotActions(c, store))
    status = router.handle_update({"message": {"chat": {"id": 42}, "text": "/status"}})
    snap = router.handle_update({"message": {"chat": {"id": 42}, "text": "/snap"}})
    assert status[0].text == "Watching is off" and snap[0].text == "Watching is off."
    c.switch_on()
    assert router.handle_update({"message": {"chat": {"id": 42}, "text": "/status"}})[0].text == "Armed: yes"


def test_pairing_a_phone_goes_through_the_store(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("1:A", [42]))
    a = AppBotActions(controller()[0], store)
    a.add_chat(7)
    assert a.authorized_chats() == {42, 7} and store.load().chat_ids == [42, 7]


T0 = datetime(2026, 11, 19, 14, 32, 5).timestamp()


def test_app_bot_actions_mute_while_off_saves_the_end_time(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("1:A", [42]))
    c, _, _ = controller()
    router = CommandRouter(PairingCodes(), AppBotActions(c, store, unix_clock=lambda: T0))
    reply = router.handle_update({"message": {"chat": {"id": 42}, "text": "/mute 2h"}})
    assert reply[0].text == "🔕 Muted until 16:32. Still recording; person alerts are held back. /unmute to end."
    state = store.load()
    assert state.muted_until == T0 + 7200 and state.chat_ids == [42] and state.bot_token == "1:A"
    assert router.handle_update({"message": {"chat": {"id": 42}, "text": "/mute 3d"}})[0].text == (
        "Use /mute, /mute 30m or /mute 2h (1 minute to 24 hours).")
    assert store.load().muted_until == T0 + 7200                     # bad input changes nothing


def test_mute_24h_while_off_says_tomorrow(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("1:A", [42]))
    a = AppBotActions(controller()[0], store, unix_clock=lambda: T0)
    assert a.mute(1440).startswith("🔕 Muted until tomorrow 14:32.")


def test_unmute_while_off(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.save(State("1:A", [42], muted_until=T0 + 600))
    a = AppBotActions(controller()[0], store, unix_clock=lambda: T0)
    assert a.unmute() == "🔔 Unmuted." and store.load().muted_until is None
    assert a.unmute() == "Not muted."
    store.update(lambda s: setattr(s, "muted_until", T0 - 1))       # it ran out while OFF
    assert a.unmute() == "Not muted." and store.load().muted_until is None


def test_mute_and_unmute_while_on_go_to_the_service(tmp_path):
    c, _, _ = controller()
    a = AppBotActions(c, StateStore(tmp_path / "state.json"), unix_clock=lambda: T0)
    c.switch_on()
    assert a.mute(30) == "service muted 30" and a.unmute() == "service unmuted"
    assert not (tmp_path / "state.json").exists()                    # the service keeps the state itself


def test_listening_while_off_does_not_load_opencv():
    code = ("import sys; import sentryzero.cctv_controller, sentryzero.bot;"
            "print('cv2' in sys.modules, 'sentryzero.service' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False False"


# -- final review fixes ------------------------------------------------------------------------

import gc  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import weakref  # noqa: E402


class SlowStopSvc(Svc):
    """Takes 10 s to stop (a clip uploading) unless hurried."""
    def __init__(self, obeys_hurry=True):
        super().__init__()
        self.asked, self.hurried, self.obeys_hurry = threading.Event(), False, obeys_hurry

    def run(self):
        self.asked.wait(5)
        for _ in range(100):
            if self.hurried and self.obeys_hurry:
                return 0
            time.sleep(0.1)
        return 0

    def request_stop(self, fast=False):
        super().request_stop(fast)
        self.asked.set()

    def hurry(self):
        self.hurried = True


def slow_controller(**svc_kw):
    svcs = []
    c = CctvController(lambda record_only, exit_fn: svcs.append(SlowStopSvc(**svc_kw)) or svcs[-1],
                       lambda request: None, threaded=True)
    c.open()
    c.switch_on()
    return c, svcs


def test_hurry_cuts_a_slow_normal_stop_short():
    c, svcs = slow_controller()
    threading.Timer(0.3, lambda: c.hurry()).start()       # SIGTERM while OFF is finishing
    started = time.monotonic()
    c.switch_off()
    assert time.monotonic() - started < 1.5 and svcs[0].hurried and not c.is_on


def test_hurry_stops_waiting_2_s_later_even_if_cctv_does_not_finish():
    c, _ = slow_controller(obeys_hurry=False)
    threading.Timer(0.2, lambda: c.hurry()).start()
    started = time.monotonic()
    c.switch_off()
    assert 2.0 <= time.monotonic() - started < 3.0 and not c.is_on


def test_the_stopped_service_is_freed_at_once():
    class Cyclic(Svc):
        def __init__(self):
            super().__init__()
            self.me = self                # like the real Service (StallGuard, Notifier callbacks)

    refs = []

    def build(record_only, exit_fn):
        s = Cyclic()
        refs.append(weakref.ref(s))
        return s

    c = CctvController(build, lambda request: None, threaded=False)
    gc.disable()
    try:
        c.switch_on()
        c.switch_off()
        assert refs[0]() is None          # its camera memory is free for the next ON
    finally:
        gc.enable()


def test_open_remembers_when_the_screen_opened():
    c = CctvController(lambda r, e: Svc(), lambda request: None, threaded=False, wallclock=lambda: 1234.0)
    c.open()
    assert c.opened_at == 1234.0


def test_the_app_off_listener_ignores_commands_from_before_the_screen_opened(tmp_path):
    from sentryzero.settings import Settings
    from sentryzero.ui.app import make_cctv
    from sentryzero.ui_settings import UiSettingsStore

    store = StateStore(tmp_path / "state.json")
    store.save(State("123:abc", [7], False))
    cctv = make_cctv(Settings(state_path=tmp_path / "state.json"), store, UiSettingsStore(tmp_path / "ui.json"))
    cctv.opened_at = 5000.0
    assert cctv._make_off_poller(cctv.request).ignore_before == 5000.0


def test_threaded_on_returns_at_once_and_finishes_in_the_background():
    go, svcs = threading.Event(), []

    def build(record_only, exit_fn):
        go.wait(2)
        svcs.append(Svc())
        return svcs[-1]

    c = CctvController(build, lambda request: None, threaded=True)
    c.switch_on()
    assert c.starting and not c.is_on
    go.set()
    for _ in range(100):
        if c.is_on:
            break
        threading.Event().wait(0.02)
    assert c.is_on and not c.starting and svcs[0].ran


def test_second_on_while_starting_is_ignored():
    go, built = threading.Event(), []

    def build(record_only, exit_fn):
        built.append(1)
        go.wait(2)
        return Svc()

    c = CctvController(build, lambda request: None, threaded=True)
    c.switch_on()
    c.switch_on()
    go.set()
    threading.Event().wait(0.3)
    assert built == [1]


def test_close_while_starting_waits_then_switches_off():
    go, svcs = threading.Event(), []

    def build(record_only, exit_fn):
        go.wait(2)
        svcs.append(Svc())
        return svcs[-1]

    c = CctvController(build, lambda request: None, threaded=True)
    c.switch_on()
    threading.Timer(0.2, go.set).start()
    c.close(fast=False)
    assert not c.is_on and not c.starting
    assert getattr(svcs[0], "discarded", False) and not svcs[0].ran   # no "online"/"stopped" messages


def test_failed_background_start_is_reported_once():
    def build(record_only, exit_fn):
        raise RuntimeError("camera busy")

    c = CctvController(build, lambda request: None, threaded=True)
    c.switch_on()
    for _ in range(100):
        if not c.starting:
            break
        threading.Event().wait(0.02)
    assert isinstance(c.take_start_error(), RuntimeError) and c.take_start_error() is None and not c.is_on



def test_a_start_that_was_told_to_stop_never_shows_as_on():
    go, svcs = threading.Event(), []

    def build(record_only, exit_fn):
        go.wait(5)                     # longer than the fast stop waits
        svcs.append(Svc())
        return svcs[-1]

    c = CctvController(build, lambda request: None, threaded=True)
    c.switch_on()
    c.hurry()
    c.close(fast=True)                     # gives up waiting: the start is still running
    go.set()
    threading.Event().wait(0.1)
    for _ in range(100):
        if getattr(svcs[0], "discarded", False):
            break
        threading.Event().wait(0.02)
    assert getattr(svcs[0], "discarded", False) and not c.is_on and c.service is None


def test_an_old_start_error_is_gone_after_reopening():
    def build(record_only, exit_fn):
        raise RuntimeError("camera busy")

    c = CctvController(build, lambda request: None, threaded=True)
    c.open()
    c.switch_on()
    for _ in range(100):
        if not c.starting:
            break
        threading.Event().wait(0.02)
    c.close(fast=False)
    c.open()
    assert c.take_start_error() is None


def test_no_off_listener_beside_a_new_start():
    poller, go, calls = Poller(), threading.Event(), []

    def build(record_only, exit_fn):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("camera busy")
        go.wait(2)
        return Svc()

    c = CctvController(build, lambda request: poller, threaded=False)
    c._threaded = True                              # listen inline, start in the background
    c._listen = lambda: setattr(c, "_listened", getattr(c, "_listened", 0) + 1)
    c.switch_on()
    for _ in range(100):
        if not c.starting:
            break
        threading.Event().wait(0.02)
    c.switch_on()                                   # ON again before the screen took the error
    assert c.starting
    c.take_start_error()
    assert getattr(c, "_listened", 0) == 0          # no OFF listener while CCTV starts
    go.set()
    c.close(fast=False)


def test_off_status_shows_device_lines(tmp_path, monkeypatch):
    facts = DeviceFacts(12, 48.0, WifiInfo(None), None, 20.5, used_gb=1.0, limit_gb=4.0)
    monkeypatch.setattr(cctv_controller, "read_device_facts", lambda clips_dir, recording=None: facts)
    store = StateStore(tmp_path / "state.json")
    store.save(State("1:A", [42], muted_until=T0 + 600))
    a = AppBotActions(controller()[0], store, settings=Settings(), unix_clock=lambda: T0)
    lines = a.status_text().splitlines()
    assert lines[0] == "Watching is off"
    assert "CPU: 12% · 48 °C" in lines and "Storage: 1.0 of 4 GB used · 20.5 GB free on the card" in lines
    assert lines[-1] == "🔕 Muted until 14:42"
    assert AppBotActions(controller()[0], store).status_text() == "Watching is off"
    store.update(lambda s: setattr(s, "muted_until", T0 + 20 * 3600))   # ends on the next day
    assert a.status_text().splitlines()[-1] == "🔕 Muted until tomorrow 10:32"


def test_off_status_uses_the_setup_limit(tmp_path):
    from dataclasses import replace

    from sentryzero.ui_settings import UiSettingsStore

    settings = Settings()
    settings = replace(settings, recording=replace(settings.recording, clips_dir=tmp_path / "clips"))
    (tmp_path / "ui.json").write_text('{"storage_limit_mb": 500}')
    store = StateStore(tmp_path / "state.json")
    a = AppBotActions(controller()[0], store, settings=settings, ui_store=UiSettingsStore(tmp_path / "ui.json"))
    assert "of 0.5 GB used" in a.status_text()
