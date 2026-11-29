import threading
import time
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from sentryzero.bot import CommandRouter
from sentryzero.connection import Outage, WatchedClient
from sentryzero.pairing import PairingCodes
from sentryzero.person import Detection
from sentryzero.power import PowerReading
from sentryzero.status_report import DeviceFacts
from sentryzero.sysinfo import WifiInfo
from sentryzero.service import HUNG_TEXT, BotPoller, Service, StallGuard
from sentryzero.settings import AlertSettings, CameraSettings, RecordingSettings, Settings
from sentryzero.state import State, StateStore
from sentryzero.telegram import TelegramError

Usage = namedtuple("Usage", "total used free")
OWNER = 42
W, H = 640, 480
SQ = 160  # square side in pixels


def blank():
    return np.full((H, W, 3), 100, np.uint8)


def with_square():
    f = blank()
    f[100:100 + SQ, 200:200 + SQ] = 255
    return f


class FakeSource:
    def __init__(self, frames):
        self.frames = list(frames)
        self.closed = False

    def read(self):
        return self.frames.pop(0) if self.frames else None

    def close(self):
        self.closed = True


def event_frames():
    return [blank() for _ in range(20)] + [with_square() for _ in range(30)] + [blank() for _ in range(250)]


class FakeDetector:
    def __init__(self, sees_people=True):
        self.sees_people = sees_people

    def detect(self, frame):
        if self.sees_people and frame[100 + SQ // 2, 200 + SQ // 2, 0] == 255:
            return [Detection(200, 100, 200 + SQ, 100 + SQ, 0.9)]
        return []


class FakeClient:
    def __init__(self, fail=False, updates=None):
        self.fail = fail
        self.messages, self.photos, self.videos, self.offsets = [], [], [], []
        self.silent, self.edits, self.pins, self.unpins = [], [], [], []
        self.photo_jpegs, self.media_jpegs = [], []  # the JPEG bytes of each photo sent / photo edit
        self.photo_silent, self.media_edits = [], []  # per photo: sent silently; (chat, id, caption) per photo edit
        self.updates = list(updates or [])

    def _check(self):
        if self.fail:
            raise TelegramError("offline")

    def send_message(self, chat_id, text, silent=False):
        self._check()
        self.messages.append((chat_id, text))
        self.silent.append(silent)
        return {"message_id": 100 + len(self.messages)}

    def edit_message_text(self, chat_id, message_id, text):
        self._check()
        self.edits.append((chat_id, message_id, text))

    def pin_chat_message(self, chat_id, message_id, silent=True):
        self._check()
        self.pins.append((chat_id, message_id))

    def unpin_chat_message(self, chat_id, message_id):
        self._check()
        self.unpins.append((chat_id, message_id))

    def send_photo(self, chat_id, jpeg, caption="", silent=False):
        self._check()
        self.photos.append((chat_id, caption))
        self.photo_jpegs.append(jpeg)
        self.photo_silent.append(silent)
        return {"message_id": 500 + len(self.photos)}

    def edit_message_media(self, chat_id, message_id, jpeg, caption=""):
        self._check()
        self.media_edits.append((chat_id, message_id, caption))
        self.media_jpegs.append(jpeg)

    def send_video(self, chat_id, path, caption=""):
        self._check()
        self.videos.append((chat_id, path, caption))

    def get_updates(self, offset=None, timeout_s=30):
        self.offsets.append(offset)
        return self.updates.pop(0) if self.updates else []


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 1 / 15
        return self.t


def touching_writer(path, fps, size):
    path.touch()

    class W:
        def write(self, f):
            pass

        def close(self):
            pass

    return W()


def make_service(tmp_path, frames, armed=True, client=None, detector=None, recorder=None,
                 power=lambda: None, power_check_s=30.0, stall_timeout_s=30.0, exit_fn=lambda code: None,
                 flush_timeout_s=0.2, clock=None, unix_clock=None, device_facts=None, alerts=None,
                 keep_state=False, recording=None, **kw):
    # exit_fn: never the real os._exit in tests, which would end pytest itself
    # alerts: the pinned still-alive message is OFF unless a test asks for it (simple message counts)
    # keep_state: start from the state.json an earlier run left behind (the next CCTV session)
    settings = Settings(camera=CameraSettings(width=W, height=H, fps=15),
                        recording=RecordingSettings(clips_dir=tmp_path / "clips", **(recording or {})),
                        alerts=alerts or AlertSettings(still_alive_min=0),
                        state_path=tmp_path / "state.json")
    store = StateStore(settings.state_path)
    if not keep_state:
        store.save(State("123:abc", [OWNER], armed))
    client = client or FakeClient()
    svc = Service(settings, store, FakeSource(frames), detector or FakeDetector(), client,
                  clock=clock or Clock(), wallclock=lambda: datetime(2026, 11, 19, 14, 32, 5),
                  disk_usage=lambda p: Usage(10**12, 0, 10**11), writer_factory=touching_writer,
                  poll_bot=kw.pop("poll_bot", False), threaded_detector=False, sleep=lambda s: None,
                  flush_timeout_s=flush_timeout_s, recorder=recorder, power=power, power_check_s=power_check_s,
                  stall_timeout_s=stall_timeout_s, exit_fn=exit_fn,
                  unix_clock=unix_clock or (lambda: datetime(2026, 11, 19, 14, 32, 5).timestamp()),
                  device_facts=device_facts, **kw)
    return svc, client


def test_person_event_end_to_end(tmp_path):
    svc, client = make_service(tmp_path, event_frames())
    assert svc.run(max_frames=300) == 0
    assert client.messages[0] == (OWNER, "📷 SentryZero online · Armed")
    assert len(client.photos) == 1 and client.photos[0][1] == "🚶 Person detected · 14:32:05"
    clips = sorted((tmp_path / "clips").glob("*.mp4"))
    assert len(clips) == 1 and clips[0].with_suffix(".jpg").exists()
    assert len(client.videos) == 1
    _, path, caption = client.videos[0]
    assert path == clips[0] and caption.startswith("🎞 Clip · 14:32:05 · ")


def test_motion_without_person_records_but_stays_quiet(tmp_path):
    svc, client = make_service(tmp_path, event_frames(), detector=FakeDetector(sees_people=False))
    svc.run(max_frames=300)
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 1
    assert client.photos == [] and client.videos == []


def test_disarmed_records_nothing(tmp_path):
    svc, client = make_service(tmp_path, event_frames(), armed=False)
    svc.run(max_frames=300)
    assert not list((tmp_path / "clips").glob("*.mp4"))
    assert client.messages == [(OWNER, "📷 SentryZero online · Disarmed"), (OWNER, "📴 SentryZero stopped · not watching")]
    assert client.photos == [] and client.videos == []


def test_clean_stop_tells_the_owner_it_is_no_longer_watching(tmp_path):
    # It only runs while the app is open, so closing the app must not look like silence.
    svc, client = make_service(tmp_path, event_frames())
    assert svc.run(max_frames=300) == 0
    assert client.messages[-1] == (OWNER, "📴 SentryZero stopped · not watching")


def test_service_reports_camera_failure(tmp_path):
    svc, client = make_service(tmp_path, [])
    assert svc.run() == 1
    assert client.messages[-1] == (OWNER, "⚠️ Camera error: no frames. Stopped · not watching.")
    assert (OWNER, "📴 SentryZero stopped · not watching") not in client.messages


def test_service_records_without_internet(tmp_path):
    svc, _ = make_service(tmp_path, event_frames(), client=FakeClient(fail=True))
    assert svc.run(max_frames=300) == 0
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 1


def test_snapshot_and_status_text(tmp_path):
    svc, _ = make_service(tmp_path, [blank() for _ in range(30)])
    svc.run(max_frames=30)
    assert svc.snapshot()[:2] == b"\xff\xd8"
    lines = svc.status_text().split("\n")
    assert len(lines) == 8
    assert lines[0] == "Armed: yes" and lines[1].startswith("Uptime: ")
    assert lines[3] == "Last event: none"
    assert next(l for l in lines if l.startswith("Storage")) == "Storage: 0.0 of 4 GB used · 100.0 GB free on the card"
    assert next(l for l in lines if l.startswith("Battery")) == "Battery: n/a"


class HookSource(FakeSource):
    """Calls hook() just before delivering frame number `at` (1-based), like a bot command arriving."""

    def __init__(self, frames, at, hook=None):
        super().__init__(frames)
        self.n, self.at, self.hook = 0, at, hook

    def read(self):
        self.n += 1
        if self.n == self.at and self.hook:
            self.hook()
        return super().read()


def test_disarm_from_bot_thread_applies_on_next_frame(tmp_path):
    frames = [blank() for _ in range(20)] + [with_square() for _ in range(30)]
    svc, _ = make_service(tmp_path, [])
    svc.source = HookSource(frames, at=21, hook=svc.disarm)
    svc.run(max_frames=50)
    assert not list((tmp_path / "clips").glob("*.mp4"))   # motion after disarm recorded nothing
    assert StateStore(tmp_path / "state.json").load().armed is False
    assert svc.status_text().startswith("Armed: no")


class RouterActions:
    def __init__(self):
        self.chats = {OWNER}

    def arm(self):
        pass

    def disarm(self):
        pass

    def snapshot(self):
        return None

    def status_text(self):
        return "Armed: yes"

    def authorized_chats(self):
        return self.chats

    def add_chat(self, chat_id):
        self.chats.add(chat_id)


def test_bot_poller_advances_offset():
    update = {"update_id": 7, "message": {"chat": {"id": OWNER}, "text": "/status"}}
    client = FakeClient(updates=[[update]])
    poller = BotPoller(client, CommandRouter(PairingCodes(), RouterActions()))
    poller.poll_once()
    poller.poll_once()
    assert client.messages == [(OWNER, "Armed: yes")]
    assert client.offsets == [None, 8]


def test_clip_in_progress_is_sent_when_camera_dies(tmp_path):
    frames = [blank() for _ in range(20)] + [with_square() for _ in range(30)]
    svc, client = make_service(tmp_path, frames)
    assert svc.run() == 1
    assert len(client.photos) == 1 and len(client.videos) == 1


class RaisingSource(FakeSource):
    def read(self):
        raise RuntimeError("usb glitch")


def test_unexpected_error_is_reported_before_exit(tmp_path):
    svc, client = make_service(tmp_path, [])
    svc.source = RaisingSource([])
    assert svc.run() == 1
    assert client.messages[-1] == (OWNER, "⚠️ SentryZero error: RuntimeError. Stopped · not watching.")


class FakeRecorder:
    def __init__(self, path):
        self.path, self.starts, self.stops, self.recording, self.current_path = path, 0, 0, False, None

    def push(self, frame):
        pass

    def start(self):
        self.starts += 1
        self.recording, self.current_path = True, self.path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()
        return self.path

    def stop(self):
        self.stops += 1
        self.recording, self.current_path = False, None
        return self.path


def test_service_uses_the_recorder_it_is_given(tmp_path):
    rec = FakeRecorder(tmp_path / "clips" / "hw.mp4")
    svc, client = make_service(tmp_path, event_frames(), recorder=rec)
    svc.run(max_frames=300)
    assert (rec.starts, rec.stops) == (1, 1)
    assert client.videos[0][1] == rec.path


def test_power_alerts_reach_telegram(tmp_path):
    readings = iter([PowerReading(80, "Charging")] + [PowerReading(80, "Discharging")] * 100)
    svc, client = make_service(tmp_path, [blank() for _ in range(60)], power=lambda: next(readings),
                               power_check_s=1.0)
    svc.run(max_frames=60)
    assert (OWNER, "🔌 External power lost · battery 80%") in client.messages


def test_status_shows_the_battery_state(tmp_path):
    svc, _ = make_service(tmp_path, [blank()], power=lambda: PowerReading(82, "Discharging"))
    lines = svc.status_text().split("\n")
    assert next(l for l in lines if l.startswith("Battery")) == "Battery: 82% (on battery)"


FACTS = DeviceFacts(42, 51.2, WifiInfo(True, "HomeWiFi", -58), PowerReading(81, "Charging"), 12.4)


def test_status_text_has_session_and_device_lines(tmp_path):
    svc, _ = make_service(tmp_path, [blank() for _ in range(5)], device_facts=lambda: FACTS)
    svc.run(max_frames=5)
    assert svc.status_lines() == [
        "Armed: yes", "Uptime: 0h 0m", "Clips since start: 0 · person alerts: 0", "Last event: none",
        "CPU: 42% · 51 °C", "Wi-Fi: HomeWiFi · -58 dBm", "Battery: 81% (charging)", "Storage: n/a"]


def test_since_start_counts_survive_midnight(tmp_path):
    svc, _ = make_service(tmp_path, event_frames())
    svc.run(max_frames=300)
    svc._wallclock = lambda: datetime(2026, 11, 20, 0, 0, 1)
    st = svc.status()
    assert (st.clips_today, st.clips_since_start, st.alerts_since_start) == (0, 1, 1)


def test_stop_signal_mid_clip_still_sends_the_clip(tmp_path):
    class StoppedSource(FakeSource):
        def read(self):
            if len(self.frames) == 250:                       # right after the person walked through
                raise KeyboardInterrupt
            return super().read()

    svc, client = make_service(tmp_path, [])
    svc.source = StoppedSource(event_frames())
    assert svc.run() == 0
    assert len(client.videos) == 1


def test_stall_guard_fires_once_after_the_timeout():
    now = [0.0]
    fired = []
    guard = StallGuard(30, lambda: fired.append(now[0]), clock=lambda: now[0])
    guard.alive()
    now[0] = 29.0
    assert guard.check() is False
    now[0] = 30.0
    assert guard.check() is True
    now[0] = 45.0
    assert guard.check() is False
    assert fired == [30.0]


def test_stall_guard_stays_quiet_while_frames_arrive():
    now = [0.0]
    guard = StallGuard(30, lambda: pytest.fail("fired while frames were arriving"), clock=lambda: now[0])
    for t in range(0, 300, 10):
        now[0] = float(t)
        guard.alive()
        now[0] = t + 5.0
        assert guard.check() is False


def test_hung_camera_is_reported_and_the_app_exits(tmp_path):
    # A hung camera doesn't fail, it just never returns a frame: the guard thread must act.
    release = threading.Event()

    class HungSource(FakeSource):
        def read(self):
            if self.frames:
                return super().read()
            release.wait(10)                                  # stuck inside the camera library
            raise KeyboardInterrupt                           # (only so the test run ends)

    exits = []

    def fake_exit(code):
        exits.append(code)
        release.set()

    svc, client = make_service(tmp_path, [], stall_timeout_s=0.5, exit_fn=fake_exit)
    svc.source = HungSource([blank() for _ in range(5)])
    svc.run()
    assert exits == [1]
    assert (OWNER, "⚠️ Camera stopped delivering frames. Stopped · not watching.") in client.messages


class Endless(FakeSource):
    """A camera that never runs out of frames: event frames first, then empty scene forever."""
    def read(self):
        return self.frames.pop(0) if self.frames else blank()


def test_request_stop_ends_cleanly_and_announces_it(tmp_path):
    svc, client = make_service(tmp_path, [])
    svc.source = Endless([])
    t = threading.Thread(target=svc.run)
    t.start()
    time.sleep(0.3)
    svc.request_stop()
    t.join(5)
    assert not t.is_alive() and client.messages[-1] == (OWNER, "📴 SentryZero stopped · not watching")


def test_fast_stop_does_not_wait_for_queued_clip_uploads(tmp_path):
    slow = FakeClient()
    slow.send_video = lambda chat, path, caption="": time.sleep(10)
    svc, _ = make_service(tmp_path, [], client=slow, flush_timeout_s=5.0)  # a normal stop would wait 30 s
    svc.source = Endless(event_frames())
    t = threading.Thread(target=svc.run)
    t.start()
    time.sleep(1.0)                                 # the person clip has ended and its upload is running
    started = time.monotonic()
    svc.request_stop(fast=True)
    t.join(10)
    assert time.monotonic() - started < 2.5
    assert (OWNER, "📴 SentryZero stopped · not watching") in slow.messages   # still sent, beside the upload


def test_status_counts_clips_and_alerts(tmp_path):
    svc, _ = make_service(tmp_path, event_frames())
    svc.run(max_frames=300)
    st = svc.status()
    assert (st.clips_today, st.alerts_today) == (1, 1) and st.last_event[1] == "person"
    assert st.armed is True


def test_daily_counts_start_again_on_a_new_day(tmp_path):
    svc, _ = make_service(tmp_path, event_frames())
    svc.run(max_frames=300)
    svc._wallclock = lambda: datetime(2026, 11, 20, 0, 0, 1)
    assert (svc.status().clips_today, svc.status().alerts_today) == (0, 0)


def test_skip_pending_drops_old_commands():
    client = FakeClient(updates=[[{"update_id": 41, "message": {"chat": {"id": OWNER}, "text": "/disarm"}}]])
    poller = BotPoller(client, CommandRouter(PairingCodes(), None))
    assert poller.skip_pending() == 42 and client.offsets == [-1]


def test_skip_pending_keeps_the_offset_when_telegram_fails():
    client = FakeClient(fail=True)
    client.get_updates = lambda offset=None, timeout_s=30: client._check()
    poller = BotPoller(client, CommandRouter(PairingCodes(), None), offset=7)
    assert poller.skip_pending() == 7


def test_photo_sends_the_latest_frame(tmp_path):
    svc, client = make_service(tmp_path, [blank() for _ in range(3)])
    assert svc.send_photo() is False and svc.latest_frame() is None    # no picture yet
    svc.run()
    assert svc.latest_frame() is not None and svc.send_photo() is True
    svc.notifier.drain_once(force=True)
    assert client.photos[-1] == (OWNER, "📸 Photo · 14:32:05")


def test_bot_commands_go_to_the_given_actions_from_the_given_offset(tmp_path):
    update = {"update_id": 8, "message": {"chat": {"id": OWNER}, "text": "/status"}}
    client = FakeClient(updates=[[update]])
    svc, _ = make_service(tmp_path, [], client=client, poll_bot=True, bot_actions=RouterActions(), bot_offset=8)
    svc.poller.poll_once()
    assert client.offsets == [8] and client.messages == [(OWNER, "Armed: yes")]


def test_record_only_queues_nothing_and_marks_no_clip_as_sent(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    svc, _ = make_service(tmp_path, event_frames(), client=NullTelegramClient())
    svc.run()
    clips = list((tmp_path / "clips").glob("*.mp4"))
    assert len(clips) == 1 and not list((tmp_path / "clips").glob("*.sent"))


# -- final review fixes ------------------------------------------------------------------------

STOPPED = "📴 SentryZero stopped · not watching"


class SlowFrames(FakeSource):
    """Motion that never ends, at about 100 frames a second."""
    def read(self):
        time.sleep(0.01)
        return self.frames.pop(0) if self.frames else with_square()


def test_fast_stop_says_stopped_before_the_clip_is_closed(tmp_path):
    events = []

    class SlowCloseRecorder(FakeRecorder):
        def stop(self):
            if self.recording:
                time.sleep(0.5)                 # the MP4 index rewrite of a long clip
                events.append("clip closed")
            return super().stop()

    client = FakeClient()
    send = client.send_message
    client.send_message = lambda chat, text: (events.append(text), send(chat, text))
    rec = SlowCloseRecorder(tmp_path / "clips" / "hw.mp4")
    svc, _ = make_service(tmp_path, [], client=client, recorder=rec)
    svc.source = SlowFrames([blank() for _ in range(20)])
    t = threading.Thread(target=svc.run)
    t.start()
    time.sleep(0.6)
    assert rec.recording                        # a clip is in progress when the app is closed
    svc.request_stop(fast=True)
    t.join(5)
    assert events.index(STOPPED) < events.index("clip closed")


def test_the_service_poller_ignores_commands_from_before_the_screen_opened(tmp_path):
    svc, _ = make_service(tmp_path, [], poll_bot=True, bot_ignore_before=1234.0)
    assert svc.poller.ignore_before == 1234.0


def test_discard_frees_the_camera_without_any_message(tmp_path):
    svc, client = make_service(tmp_path, [blank()])
    svc.discard()
    assert svc.source.closed and client.messages == [] and client.photos == []


# -- still-alive message and the news the owner never got ----------------------------------------

STILL_ALIVE = AlertSettings(still_alive_min=1)
STOPPED_PIN = "📌 SentryZero · 📴 stopped 14:32 · not watching"
T0 = datetime(2026, 11, 19, 14, 32, 5).timestamp()   # make_service's Unix time
UNDELIVERED_STOP = "Last time: stopped 14:32, but there was no internet to tell you."


class JumpClock(Clock):
    """The test Clock, safe to move forward from a hook while other threads read it."""

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()

    def __call__(self):
        with self._lock:
            return super().__call__()

    def jump(self, seconds):
        with self._lock:
            self.t += seconds


class StepsSource(FakeSource):
    """Calls steps[n]() just before delivering frame number n (1-based)."""

    def __init__(self, frames, steps):
        super().__init__(frames)
        self.n, self.steps = 0, steps

    def read(self):
        self.n += 1
        if self.n in self.steps:
            self.steps[self.n]()
        return super().read()


class LoggingClient(FakeClient):
    """Also keeps every text sent or edited in one list, in order."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.log = []

    def send_message(self, chat_id, text, silent=False):
        self.log.append(text)
        return super().send_message(chat_id, text, silent)

    def edit_message_text(self, chat_id, message_id, text):
        self.log.append(text)
        super().edit_message_text(chat_id, message_id, text)


def wait_for(condition, timeout_s=5.0):
    end = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def offline_source(svc, frames, steps=None):
    """For a run while Telegram is unreachable: hurry the notifier at the first frame (start() undoes an
    earlier hurry), so the last flush gives up after notifier.HURRY_S instead of retrying for 10 s."""
    svc.source = StepsSource(frames, {1: svc.notifier.hurry, **(steps or {})})


def state_of(tmp_path):
    return StateStore(tmp_path / "state.json").load()


def test_still_alive_message_is_pinned_at_start_and_edited_every_n_minutes(tmp_path):
    clock, client = JumpClock(), LoggingClient()
    svc, _ = make_service(tmp_path, [], client=client, clock=clock, alerts=STILL_ALIVE,
                          stall_timeout_s=3600, device_facts=lambda: FACTS)   # a 61 s jump isn't a hung camera

    def a_minute_later():
        wait_for(lambda: client.pins)                 # the first status is out and pinned
        clock.jump(61)

    svc.source = StepsSource([blank() for _ in range(10)],
                             {5: a_minute_later, 8: lambda: wait_for(lambda: client.edits)})
    assert svc.run(max_frames=10) == 0
    first = client.silent.index(True)
    message_id = 100 + first + 1
    assert client.messages[first][1].startswith("📌 SentryZero · 🟢 watching · alive 14:32\nArmed: yes\n")
    assert client.messages[first][1].endswith("Updated every 1 min. An old time means the camera isn't reporting.")
    assert client.silent.count(True) == 1 and client.pins == [(OWNER, message_id)]
    assert client.edits[0][:2] == (OWNER, message_id)
    assert client.edits[0][2].startswith("📌 SentryZero · 🟢 watching · alive 14:32")
    assert client.edits[-1] == (OWNER, message_id, STOPPED_PIN)
    assert client.log[-2:] == [STOPPED, STOPPED_PIN]          # "stopped" goes out before the final edit


def test_closing_the_app_says_stopped_then_edits_the_status_in_time(tmp_path):
    client = LoggingClient()
    svc, _ = make_service(tmp_path, [], client=client, alerts=STILL_ALIVE, device_facts=lambda: FACTS,
                          flush_timeout_s=5.0)
    svc.source = Endless([])
    t = threading.Thread(target=svc.run, daemon=True)
    t.start()
    try:
        wait_for(lambda: client.pins)                 # the status is pinned: CCTV is watching
    finally:
        started = time.monotonic()
        svc.request_stop(fast=True)                   # the app is being closed
        t.join(10)
    assert time.monotonic() - started < 2.5
    assert client.log[-1] == STOPPED_PIN and STOPPED in client.log[:-1]


def test_status_is_updated_at_once_when_marked_dirty(tmp_path):
    # /mute, /unmute and reconnecting (later tasks) set _status_dirty from other threads.
    client = FakeClient()
    svc, _ = make_service(tmp_path, [], client=client, alerts=STILL_ALIVE, device_facts=lambda: FACTS)

    def mark_dirty():
        wait_for(lambda: client.pins)
        svc._status_dirty.set()

    svc.source = StepsSource([blank() for _ in range(10)],
                             {3: mark_dirty, 6: lambda: wait_for(lambda: client.edits)})
    assert svc.run(max_frames=10) == 0                            # no clock jump was needed
    assert client.edits[0][2].startswith("📌 SentryZero · 🟢 watching · alive 14:32")
    assert not svc._status_dirty.is_set()


def test_a_news_write_that_fails_never_stops_cctv_or_the_stop_message(tmp_path, monkeypatch):
    svc, client = make_service(tmp_path, [blank() for _ in range(5)])

    def read_only(change):
        raise OSError("read-only file system")

    monkeypatch.setattr(svc.store, "update", read_only)
    assert svc.run(max_frames=5) == 0
    assert [text for _, text in client.messages] == ["📷 SentryZero online · Armed", STOPPED]


def test_still_alive_off_sends_no_status_message(tmp_path):
    svc, client = make_service(tmp_path, [blank() for _ in range(10)], alerts=AlertSettings(still_alive_min=0))
    svc.run(max_frames=10)
    assert True not in client.silent and client.pins == [] and client.edits == []
    assert [text for _, text in client.messages] == ["📷 SentryZero online · Armed", STOPPED]


def test_record_only_has_no_status_message_and_writes_no_news(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    svc, _ = make_service(tmp_path, [blank() for _ in range(10)], client=NullTelegramClient(), alerts=STILL_ALIVE)
    svc.run(max_frames=10)
    state = state_of(tmp_path)
    assert state.alive_at is None and state.news == [] and state.status_messages == {}


def pinned_earlier(tmp_path, message_id=7):
    """state.json as an earlier session with the still-alive message ON left it: its message is pinned."""
    StateStore(tmp_path / "state.json").save(State("123:abc", [OWNER], True, status_messages={OWNER: message_id}))


def test_still_alive_off_unpins_the_message_an_earlier_session_pinned(tmp_path):
    pinned_earlier(tmp_path)
    svc, client = make_service(tmp_path, [blank() for _ in range(5)], keep_state=True)
    svc.run(max_frames=5)
    assert client.unpins == [(OWNER, 7)] and client.pins == [] and True not in client.silent
    assert state_of(tmp_path).status_messages == {}


def test_still_alive_on_leaves_the_old_message_to_the_new_one(tmp_path, monkeypatch):
    pinned_earlier(tmp_path)
    svc, client = make_service(tmp_path, [blank() for _ in range(5)], keep_state=True, alerts=STILL_ALIVE,
                               device_facts=lambda: FACTS)
    asked = []
    monkeypatch.setattr(svc.notifier, "unpin_old_status", lambda: asked.append(True))
    svc.run(max_frames=5)
    assert asked == []                                # the new message unpins the old one instead
    assert client.unpins == [(OWNER, 7)] and state_of(tmp_path).status_messages == {OWNER: client.pins[0][1]}


def test_record_only_leaves_the_old_pinned_message_alone(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    pinned_earlier(tmp_path)
    svc, _ = make_service(tmp_path, [blank() for _ in range(5)], keep_state=True, client=NullTelegramClient())
    svc.run(max_frames=5)
    assert state_of(tmp_path).status_messages == {OWNER: 7}


def test_unannounced_previous_stop_is_reported_at_start(tmp_path):
    svc, client = make_service(tmp_path, [blank() for _ in range(5)])
    svc.store.update(lambda s: setattr(s, "alive_at", datetime(2026, 11, 19, 14, 30).timestamp()))
    svc.run(max_frames=5)
    assert client.messages[0][1] == (
        "📷 SentryZero online · Armed\n"
        "⚠️ Last time SentryZero stopped without saying so (power cut or crash?). Last seen alive 14:30.")
    state = state_of(tmp_path)
    assert state.news == [] and state.alive_at is None


def test_stop_message_that_never_got_out_is_told_next_time(tmp_path):
    svc, _ = make_service(tmp_path, [], client=FakeClient(fail=True))
    offline_source(svc, [blank() for _ in range(5)])
    svc.run(max_frames=5)
    assert state_of(tmp_path).news == [UNDELIVERED_STOP]

    svc, client = make_service(tmp_path, [blank() for _ in range(5)], keep_state=True)
    svc.run(max_frames=5)
    assert client.messages[0][1] == "📷 SentryZero online · Armed\n" + UNDELIVERED_STOP
    assert state_of(tmp_path).news == []


def test_stop_news_is_saved_before_the_stop_message_is_sent(tmp_path):
    class CheckingClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.news_when_stopped = []

        def send_message(self, chat_id, text, silent=False):
            if text == STOPPED:
                self.news_when_stopped.append(state_of(tmp_path).news)
            return super().send_message(chat_id, text, silent)

    client = CheckingClient()
    svc, _ = make_service(tmp_path, [blank() for _ in range(5)], client=client)
    svc.run(max_frames=5)
    assert client.news_when_stopped == [[UNDELIVERED_STOP]]
    assert state_of(tmp_path).news == []                          # delivered, so cleared


def test_camera_error_reason_is_kept_in_the_news(tmp_path):
    svc, _ = make_service(tmp_path, [], client=FakeClient(fail=True))
    offline_source(svc, [blank() for _ in range(5)])
    assert svc.run() == 1                                         # the frames run out
    state = state_of(tmp_path)
    assert state.news == ["Last time: stopped 14:32 (camera error), but there was no internet to tell you."]
    assert state.alive_at is None


def test_unexpected_error_reason_is_kept_in_the_news(tmp_path):
    def glitch():
        raise RuntimeError("usb glitch")

    svc, _ = make_service(tmp_path, [], client=FakeClient(fail=True))
    offline_source(svc, [blank() for _ in range(5)], {3: glitch})
    assert svc.run() == 1
    assert state_of(tmp_path).news == [
        "Last time: stopped 14:32 (error: RuntimeError), but there was no internet to tell you."]


def test_hung_camera_reason_is_kept_in_the_news(tmp_path):
    svc, _ = make_service(tmp_path, [blank()], client=FakeClient(fail=True), flush_timeout_s=0.0)
    svc._on_stall()
    assert state_of(tmp_path).news == [
        "Last time: stopped 14:32 (camera hung), but there was no internet to tell you."]


def test_a_hung_camera_is_announced_once_even_if_the_loop_runs_on(tmp_path):
    # In the screen app exit_fn only marks the camera as hung (the app is closed later), so the stuck
    # read can still return and the loop run on to its own stop, with a status due on the way.
    clock, client = JumpClock(), LoggingClient()
    svc, _ = make_service(tmp_path, [], client=client, clock=clock, alerts=STILL_ALIVE, stall_timeout_s=3600,
                          device_facts=lambda: FACTS, flush_timeout_s=1.0)

    def hung_then_back():
        wait_for(lambda: client.pins)
        svc._on_stall()                               # what the StallGuard thread does
        clock.jump(61)                                # the read returns, and a status would be due

    svc.source = StepsSource([blank() for _ in range(6)], {3: hung_then_back})
    svc.run(max_frames=6)
    state = state_of(tmp_path)
    assert client.log.count(HUNG_TEXT) == 1 and STOPPED not in client.log
    assert state.news == [] and state.alive_at is None
    assert client.edits[-1][2] == STOPPED_PIN


def test_a_camera_that_comes_back_while_hung_goes_out_leaves_the_status_stopped(tmp_path):
    # The real threads: the StallGuard announces the hang while the camera loop gets a frame again.
    clock, release, exits = JumpClock(), threading.Event(), []

    class StuckOnce(FakeSource):
        def __init__(self, frames):
            super().__init__(frames)
            self.n = 0

        def read(self):
            self.n += 1
            if self.n == 4:
                release.wait(10)                      # stuck inside the camera library
            return super().read()

    source = StuckOnce([blank() for _ in range(8)])

    class CameraComesBack(LoggingClient):
        def send_message(self, chat_id, text, silent=False):
            if text == HUNG_TEXT:
                clock.jump(61)                        # a status is due at the next frame
                release.set()                         # the stuck read returns...
                wait_for(lambda: source.n > 4)        # ...and that frame has been processed
            return super().send_message(chat_id, text, silent)

    client = CameraComesBack()
    svc, _ = make_service(tmp_path, [], client=client, clock=clock, alerts=STILL_ALIVE, stall_timeout_s=0.5,
                          exit_fn=exits.append, device_facts=lambda: FACTS)
    svc.source = source
    svc.run(max_frames=8)
    wait_for(lambda: exits)                           # the StallGuard thread is done too
    assert client.edits[-1][2] == STOPPED_PIN             # not replaced by a late "alive"
    assert client.log.count(HUNG_TEXT) == 1 and STOPPED not in client.log
    state = state_of(tmp_path)
    assert state.news == [] and state.alive_at is None


def test_alive_time_is_saved_at_each_status_update(tmp_path):
    clock, unix = JumpClock(), [T0]
    svc, client = make_service(tmp_path, [], clock=clock, unix_clock=lambda: unix[0], alerts=STILL_ALIVE,
                               stall_timeout_s=3600, device_facts=lambda: FACTS)
    seen = []

    def a_minute_later():
        clock.jump(61)
        unix[0] += 61

    svc.source = StepsSource([blank() for _ in range(10)],
                             {5: a_minute_later, 8: lambda: seen.append(state_of(tmp_path).alive_at)})
    svc.run(max_frames=10)
    assert seen == [T0 + 61]
    assert state_of(tmp_path).alive_at is None                    # a clean stop ends the session


def test_alive_time_is_saved_every_30_min_when_the_message_is_off(tmp_path):
    clock, unix = JumpClock(), [T0]
    svc, client = make_service(tmp_path, [], clock=clock, unix_clock=lambda: unix[0], stall_timeout_s=3600)
    seen = []

    def later(seconds):
        clock.jump(seconds)
        unix[0] += seconds

    svc.source = StepsSource([blank() for _ in range(12)], {
        3: lambda: later(1700), 5: lambda: seen.append(state_of(tmp_path).alive_at),   # not yet 30 min
        7: lambda: later(101), 9: lambda: seen.append(state_of(tmp_path).alive_at)})
    svc.run(max_frames=12)
    assert seen == [T0, T0 + 1801]
    assert client.pins == [] and client.edits == []


# -- back online after an outage -------------------------------------------------------------------

BACK = "🔌 Back online · no connection 14:32–14:37 (5 min) · meanwhile: "


def test_service_watches_its_telegram_client(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    svc, _ = make_service(tmp_path, [], poll_bot=True)
    # messages, the pinned status and commands: every Telegram call tells the watch
    assert isinstance(svc.notifier._client, WatchedClient)
    assert isinstance(svc.notifier._board._client, WatchedClient)
    assert isinstance(svc.poller._client, WatchedClient)

    svc, _ = make_service(tmp_path, [], client=NullTelegramClient())
    assert not isinstance(svc.notifier._client, WatchedClient) and svc._watch is None


def test_back_online_text_counts_what_happened_meanwhile(tmp_path):
    svc, _ = make_service(tmp_path, [])
    svc.source = HookSource(event_frames(), at=20, hook=lambda: svc._on_down(T0))
    svc.run(max_frames=300)
    assert svc._back_online_text(Outage(T0, T0 + 300)) == BACK + "1 clip, 1 person alert"
    svc._on_down(T0)                                  # a new outage: nothing has happened since
    assert svc._back_online_text(Outage(T0, T0 + 300)) == BACK + "0 clips, 0 person alerts"


@pytest.mark.parametrize("dropped, line", [
    (1, "1 message couldn't be sent in time; any clips are on the device."),
    (3, "3 messages couldn't be sent in time; any clips are on the device.")])
def test_back_online_tells_how_many_messages_couldnt_be_sent(tmp_path, monkeypatch, dropped, line):
    svc, _ = make_service(tmp_path, [])
    svc._on_down(T0)
    monkeypatch.setattr(svc.notifier, "dropped", dropped)   # dropped while Telegram was unreachable
    assert svc._back_online_text(Outage(T0, T0 + 300)).split("\n")[1:] == [line]


def test_clock_jump_never_shows_negative_minutes(tmp_path):
    svc, _ = make_service(tmp_path, [])
    assert "(0 min)" in svc._back_online_text(Outage(1000.0, 900.0))


def test_back_online_carries_news_when_the_online_message_was_dropped(tmp_path):
    svc, _ = make_service(tmp_path, [])
    svc.ledger.add(UNDELIVERED_STOP)
    svc._news_in_flight = True                        # the online message carrying it is still queued
    assert UNDELIVERED_STOP not in svc._back_online_text(Outage(T0, T0 + 300))
    svc._news_in_flight = False                       # it was dropped (too old)
    assert svc._back_online_text(Outage(T0, T0 + 300)).endswith("\n" + UNDELIVERED_STOP)


def test_reconnecting_after_two_minutes_queues_one_summary_that_clears_its_news(tmp_path):
    clock, unix = JumpClock(), [T0]
    svc, client = make_service(tmp_path, [], clock=clock, unix_clock=lambda: unix[0])
    svc.ledger.add(UNDELIVERED_STOP)

    def offline_for(seconds):                         # both clocks move: the length is judged on the monotonic one
        svc._watch.failed()
        clock.jump(seconds)
        unix[0] += seconds
        svc._watch.succeeded()

    offline_for(60)                                   # a short blip: nothing to tell
    assert not svc.notifier.drain_once(force=True) and not svc._status_dirty.is_set()
    offline_for(200)
    assert svc._status_dirty.is_set()                 # the pinned status is updated at once
    assert svc.notifier.drain_once(force=True)
    assert client.messages == [(OWNER, "🔌 Back online · no connection 14:33–14:36 (3 min) · meanwhile: "
                                       "0 clips, 0 person alerts\n" + UNDELIVERED_STOP)]
    assert state_of(tmp_path).news == []              # delivered, so cleared


def test_no_back_online_after_stopped(tmp_path):
    svc, client = make_service(tmp_path, [])
    svc._announce_stop(STOPPED)
    svc._on_back(Outage(T0, T0 + 300))                # the outage is in the news instead
    while svc.notifier.drain_once(force=True):
        pass
    assert [text for _, text in client.messages] == [STOPPED]


def test_stop_during_an_outage_is_told_next_time(tmp_path):
    clock, unix = JumpClock(), [T0]
    svc, _ = make_service(tmp_path, [], client=FakeClient(fail=True), clock=clock, unix_clock=lambda: unix[0],
                          stall_timeout_s=3600)       # the 200 s jump isn't a hung camera

    def offline_for_200_s():
        svc._watch.failed()
        clock.jump(200)
        unix[0] += 200

    offline_source(svc, [blank() for _ in range(5)], {3: offline_for_200_s})
    svc.run(max_frames=5)
    news = ["🔌 No connection since 14:32 until SentryZero stopped.",
            "Last time: stopped 14:35, but there was no internet to tell you."]
    assert state_of(tmp_path).news == news

    svc, client = make_service(tmp_path, [blank() for _ in range(5)], keep_state=True)
    svc.run(max_frames=5)
    assert client.messages[0][1] == "📷 SentryZero online · Armed\n" + "\n".join(news)
    assert state_of(tmp_path).news == []


# -- /mute ---------------------------------------------------------------------------------------

MUTE_END = "🔔 Mute ended · while muted: 1 person alert, 1 clip. All on the device (Recorded)."
HELD = "While muted: 1 person alert held back (on the device)."
ONLINE_MUTED = "📷 SentryZero online · Armed\n🔕 Muted until 15:32 (/unmute to end)"


def muted_service(tmp_path, frames, until=T0 + 3600, **kw):
    """A service whose state.json holds a mute until `until` (from /mute, maybe sent while CCTV was OFF)."""
    StateStore(tmp_path / "state.json").save(State("123:abc", [OWNER], True, muted_until=until))
    return make_service(tmp_path, frames, keep_state=True, **kw)


def texts(client):
    return [text for _, text in client.messages]


def test_muted_service_records_but_holds_person_alerts(tmp_path):
    svc, client = muted_service(tmp_path, event_frames(), device_facts=lambda: FACTS)
    assert svc.run(max_frames=300) == 0
    clips = list((tmp_path / "clips").glob("*.mp4"))
    assert len(clips) == 1 and clips[0].with_suffix(".jpg").exists()     # recorded, snapshot kept
    assert client.photos == [] and client.videos == []
    assert svc.status_lines()[-1] == "🔕 Muted until 15:32"
    st = svc.status()
    assert st.muted_until == "15:32" and (st.clips_since_start, st.alerts_since_start) == (1, 0)
    assert state_of(tmp_path).muted_until == T0 + 3600                  # still muted at the next ON


def test_a_held_alert_counts_only_for_the_mute(tmp_path):
    svc, client = muted_service(tmp_path, event_frames())
    svc._on_down(T0)                                                    # Telegram unreachable from the start
    assert svc.run(max_frames=300) == 0
    st = svc.status()
    assert (st.alerts_today, st.alerts_since_start) == (0, 0)           # "person alerts" are the ones sent
    assert (st.clips_today, st.clips_since_start) == (1, 1)             # every clip recorded counts
    assert svc._back_online_text(Outage(T0, T0 + 300)) == BACK + "1 clip, 0 person alerts"
    assert texts(client)[-1] == STOPPED + "\n" + HELD                   # the held count has it


def test_the_online_message_says_a_mute_is_running(tmp_path):
    svc, client = muted_service(tmp_path, [blank() for _ in range(5)])
    svc.ledger.add(UNDELIVERED_STOP)
    svc.run(max_frames=5)
    assert texts(client)[0] == ONLINE_MUTED + "\n" + UNDELIVERED_STOP

    svc, client = muted_service(tmp_path, [blank() for _ in range(5)], until=T0 + 20 * 3600)
    svc.run(max_frames=5)
    assert texts(client)[0] == "📷 SentryZero online · Armed\n🔕 Muted until tomorrow 10:32 (/unmute to end)"

    svc, client = muted_service(tmp_path, [blank() for _ in range(5)], until=T0 - 60)   # ran out while OFF
    svc.run(max_frames=5)
    assert texts(client)[0] == "📷 SentryZero online · Armed"


def test_mute_end_sends_a_summary(tmp_path):
    unix = [T0]
    svc, client = muted_service(tmp_path, [], unix_clock=lambda: unix[0], device_facts=lambda: FACTS)
    svc.source = HookSource(event_frames(), at=290, hook=lambda: unix.__setitem__(0, T0 + 3600))
    svc.run(max_frames=300)
    assert texts(client) == [ONLINE_MUTED, MUTE_END, STOPPED]           # nothing held at the stop
    assert client.photos == [] and client.videos == []                  # the held ones stay on the device
    assert state_of(tmp_path).muted_until is None
    assert svc.status().muted_until is None and not svc.status_lines()[-1].startswith("🔕")


def test_health_messages_still_sent_while_muted(tmp_path):
    readings = iter([PowerReading(80, "Charging")] + [PowerReading(80, "Discharging")] * 100)
    client = FakeClient()
    svc, _ = muted_service(tmp_path, [], client=client, power=lambda: next(readings), power_check_s=1.0,
                           alerts=STILL_ALIVE, device_facts=lambda: FACTS)
    svc.source = StepsSource([blank() for _ in range(60)], {5: lambda: wait_for(lambda: client.pins)})
    assert svc.run() == 1                                               # the frames run out: a camera error
    sent = texts(client)
    assert sent[0] == ONLINE_MUTED
    assert "🔌 External power lost · battery 80%" in sent
    assert sent[-1] == "⚠️ Camera error: no frames. Stopped · not watching."
    pinned = next(text for text in sent if text.startswith("📌"))
    assert "\n🔕 Muted until 15:32\n" in pinned                         # the status goes out and shows the mute
    assert client.edits[-1][2] == STOPPED_PIN


def test_unmute_replies_with_the_summary(tmp_path):
    replies = []
    svc, client = muted_service(tmp_path, [], device_facts=lambda: FACTS)
    svc.source = HookSource(event_frames(), at=290, hook=lambda: replies.append(svc.unmute()))
    svc.run(max_frames=300)
    assert replies == [MUTE_END]
    assert texts(client) == [ONLINE_MUTED, STOPPED]                     # the reply only, no message to all
    assert client.photos == [] and client.videos == []
    assert state_of(tmp_path).muted_until is None and svc.status().muted_until is None
    assert svc._status_dirty.is_set()                                   # the pinned status is updated at once
    assert svc.unmute() == "Not muted."


def test_stop_while_muted_mentions_held_alerts(tmp_path):
    svc, client = muted_service(tmp_path, event_frames())
    svc.run(max_frames=300)
    assert texts(client) == [ONLINE_MUTED, STOPPED + "\n" + HELD]
    assert state_of(tmp_path).news == []                                # delivered, so the stop news is cleared

    svc, client = muted_service(tmp_path, [blank() for _ in range(5)])  # muted, but nothing was held
    svc.run(max_frames=5)
    assert texts(client)[-1] == STOPPED


def test_held_alerts_are_kept_with_the_stop_news_until_told(tmp_path):
    # Stopped while muted and offline: the next ON tells both the stop and what the mute held back.
    svc, _ = muted_service(tmp_path, [], client=FakeClient(fail=True))
    offline_source(svc, event_frames())
    svc.run(max_frames=60)                                              # the person was seen and held back
    assert state_of(tmp_path).news == [UNDELIVERED_STOP, HELD]

    svc, client = make_service(tmp_path, [blank() for _ in range(5)], keep_state=True)
    svc.run(max_frames=5)
    assert client.messages[0][1] == ONLINE_MUTED + "\n" + UNDELIVERED_STOP + "\n" + HELD   # still muted
    assert state_of(tmp_path).news == []


def test_mute_from_the_bot_thread_is_saved_in_state(tmp_path):
    client, replies = FakeClient(), []
    svc, _ = make_service(tmp_path, [], client=client, alerts=STILL_ALIVE, device_facts=lambda: FACTS)

    def mute_from_the_phone():
        wait_for(lambda: client.pins)                                   # the first status is out
        update = {"message": {"chat": {"id": OWNER}, "text": "/mute 30m"}}
        bot = threading.Thread(target=lambda: replies.extend(svc.router.handle_update(update)))
        bot.start()
        bot.join(5)

    svc.source = StepsSource(event_frames(), {5: mute_from_the_phone, 8: lambda: wait_for(lambda: client.edits)})
    svc.run(max_frames=300)
    assert [r.text for r in replies] == [
        "🔕 Muted until 15:02. Still recording; person alerts are held back. /unmute to end."]
    assert state_of(tmp_path).muted_until == T0 + 1800
    assert "\n🔕 Muted until 15:02\n" in client.edits[0][2]             # the pinned status is edited at once
    assert client.photos == [] and client.videos == []                  # the person afterwards is held back
    assert texts(client)[-1] == STOPPED + "\n" + HELD


def test_a_mute_ending_tomorrow_says_so_in_the_reply_and_the_status(tmp_path):
    svc, _ = make_service(tmp_path, [], device_facts=lambda: FACTS)
    assert svc.mute(1440).startswith("🔕 Muted until tomorrow 14:32.")
    assert svc.status_lines()[-1] == "🔕 Muted until tomorrow 14:32"
    assert svc.status().muted_until == "14:32"                          # the CCTV screen has no room
    svc.mute(60)
    assert svc.status_lines()[-1] == "🔕 Muted until 15:32"


def test_a_mute_saved_while_cctv_was_starting_is_in_effect_when_it_runs(tmp_path):
    svc, client = make_service(tmp_path, event_frames())
    # /mute answered by the OFF listener after the Service was built, before run(): only in state.json
    StateStore(tmp_path / "state.json").update(lambda s: setattr(s, "muted_until", T0 + 3600))
    svc.run(max_frames=300)
    assert client.photos == [] and client.videos == []
    assert svc.status().muted_until == "15:32" and texts(client)[-1] == STOPPED + "\n" + HELD


def test_a_mute_that_ran_out_while_off_ends_silently(tmp_path):
    svc, client = muted_service(tmp_path, event_frames(), until=T0 - 60)
    svc.run(max_frames=300)
    assert state_of(tmp_path).muted_until is None
    assert not any(text.startswith("🔔") for text in texts(client))     # nothing was held this session
    assert len(client.photos) == 1 and len(client.videos) == 1


def test_a_clip_whose_alert_was_held_is_not_sent_when_the_mute_ends_during_it(tmp_path):
    unix = [T0]
    svc, client = muted_service(tmp_path, [], unix_clock=lambda: unix[0])
    # frame 40: the person was seen (and held back) and the clip is still recording
    svc.source = HookSource(event_frames(), at=40, hook=lambda: unix.__setitem__(0, T0 + 3600))
    svc.run(max_frames=300)
    assert MUTE_END in texts(client)
    assert client.photos == [] and client.videos == []
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 1


def test_a_clip_whose_alert_went_out_before_the_mute_is_sent_when_it_ends_muted(tmp_path):
    svc, client = make_service(tmp_path, [])
    # frame 40: the person alert went out, the clip is still recording, then /mute
    svc.source = HookSource(event_frames(), at=40, hook=lambda: svc.mute(60))
    svc.run(max_frames=300)
    assert len(client.photos) == 1 and len(client.videos) == 1           # its alert went out: so does the clip
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 1
    assert texts(client)[-1] == STOPPED
    assert svc.unmute() == "🔔 Mute ended · nothing happened while muted."   # not counted as muted


def test_a_clip_started_before_the_mute_whose_alert_was_held_is_held_and_counted(tmp_path):
    detector = FakeDetector(sees_people=False)
    svc, client = make_service(tmp_path, [], detector=detector)

    def mute_then_a_person():          # frame 25: recording (motion, no person yet); /mute; then the person
        svc.mute(60)
        detector.sees_people = True

    svc.source = HookSource(event_frames(), at=25, hook=mute_then_a_person)
    svc.run(max_frames=300)
    assert client.photos == [] and client.videos == []
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 1
    assert svc.unmute() == MUTE_END                                     # 1 person alert, 1 clip
    st = svc.status()
    assert (st.clips_since_start, st.alerts_since_start) == (1, 0)


def test_mute_while_muted_extends_it_and_keeps_the_counts(tmp_path):
    unix, replies = [T0], []
    svc, client = muted_service(tmp_path, [], unix_clock=lambda: unix[0])
    svc.source = StepsSource(event_frames(), {
        200: lambda: replies.append(svc.mute(120)),                     # until 16:32 instead of 15:32
        250: lambda: unix.__setitem__(0, T0 + 3600),                    # the first end time: still muted
        270: lambda: unix.__setitem__(0, T0 + 7200)})
    svc.run(max_frames=300)
    assert replies == ["🔕 Muted until 16:32. Still recording; person alerts are held back. /unmute to end."]
    assert texts(client).count(MUTE_END) == 1                           # the event before /mute is counted
    assert state_of(tmp_path).muted_until is None
    svc.mute(30)                                                        # a new mute counts from zero
    assert svc.unmute() == "🔔 Mute ended · nothing happened while muted."


def test_a_late_end_of_mute_write_never_clears_a_newer_mute(tmp_path):
    svc, _ = muted_service(tmp_path, [], until=T0 + 60)
    save = svc._save_mute

    def mute_lands_in_between(change):           # the camera loop ended the mute; /mute comes before its write
        svc._save_mute = save
        svc.mute(30)
        save(change)

    svc._save_mute = mute_lands_in_between
    svc._check_mute(T0 + 61)
    assert state_of(tmp_path).muted_until == T0 + 1800 and svc.status().muted_until == "15:02"


def test_a_mute_ends_once_when_unmute_and_the_expiry_race(tmp_path):
    svc, client = make_service(tmp_path, [])
    for _ in range(30):
        svc.mute(1)                                                     # until T0 + 60
        before, go, reply = len(client.messages), threading.Barrier(2), []
        bot = threading.Thread(target=lambda: (go.wait(), reply.append(svc.unmute())))
        bot.start()
        go.wait()
        svc._check_mute(T0 + 61)                                        # the camera loop: it has run out
        bot.join(5)
        while svc.notifier.drain_once(force=True):
            pass
        assert (reply != ["Not muted."]) + (len(client.messages) - before) == 1   # one summary, either way
    assert state_of(tmp_path).muted_until is None


def test_a_new_recording_deletes_the_oldest_past_the_limit(tmp_path):
    old = tmp_path / "clips"
    old.mkdir()
    a, b, c = (old / n for n in ("20261101-120000.mp4", "20261102-120000.mp4", "20261103-120000.mp4"))
    for p in (a, b, c):
        p.write_bytes(b"x" * 100_000)
    svc, _ = make_service(tmp_path, event_frames(), recording=dict(storage_limit_gb=0.0003, bitrate_kbps=1))
    svc.run()
    assert not a.exists() and b.exists() and c.exists()   # 300 kB + one 10 kB piece > 300 kB: one goes


# -- storage warnings -------------------------------------------------------------------------

STORAGE_REC = dict(storage_limit_gb=0.001, bitrate_kbps=1)   # a 1 MB limit; a piece is about 10 kB


def prefill_clip(tmp_path, size):
    clips = tmp_path / "clips"
    clips.mkdir(exist_ok=True)
    clip = clips / "20261101-120000.mp4"
    clip.write_bytes(b"x" * size)
    return clip


def storage_messages(client):
    return [t for _, t in client.messages if t.startswith("💾")]


def test_storage_warning_goes_out_once_and_is_remembered(tmp_path):
    prefill_clip(tmp_path, 850_000)
    svc, client = make_service(tmp_path, [blank() for _ in range(30)], recording=STORAGE_REC)
    svc.run(max_frames=30)
    msgs = storage_messages(client)
    assert len(msgs) == 1 and msgs[0].startswith("💾 Storage 85% full")
    assert state_of(tmp_path).storage_told == 80
    svc, client = make_service(tmp_path, [blank() for _ in range(30)], recording=STORAGE_REC, keep_state=True)
    svc.run(max_frames=30)
    assert storage_messages(client) == []


def test_storage_full_says_deleting_and_frees_space(tmp_path):
    clip = prefill_clip(tmp_path, 995_000)
    svc, client = make_service(tmp_path, event_frames(), recording=STORAGE_REC)
    svc.run()
    msgs = storage_messages(client)
    assert len(msgs) == 1 and msgs[0].startswith("💾 Storage full")
    assert not clip.exists()


def test_storage_messages_ignore_mute(tmp_path):
    prefill_clip(tmp_path, 850_000)
    svc, client = make_service(tmp_path, [blank() for _ in range(30)], recording=STORAGE_REC)
    StateStore(tmp_path / "state.json").update(
        lambda s: setattr(s, "muted_until", datetime(2026, 11, 19, 20, 0).timestamp()))
    svc.state = StateStore(tmp_path / "state.json").load()
    svc._muted_until = svc.state.muted_until
    svc.run(max_frames=30)
    assert len(storage_messages(client)) == 1


def test_record_only_sends_no_storage_message(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    clip = prefill_clip(tmp_path, 995_000)
    client = NullTelegramClient()
    sent = []
    client.send_message = lambda *a, **k: sent.append(a)
    svc, _ = make_service(tmp_path, event_frames(), client=client, recording=STORAGE_REC)
    svc.run()
    assert sent == [] and not clip.exists()


def test_the_service_annotations_resolve():
    # /get reads clips_dir and recording_path; their annotations name Path, which service.py must import
    import typing

    assert typing.get_type_hints(Service.clips_dir.fget)["return"] is Path
    assert typing.get_args(typing.get_type_hints(Service.recording_path.fget)["return"]) == (Path, type(None))
