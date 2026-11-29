"""The SentryZero service: wires camera, motion, person checks, recording and Telegram together.

Threads:
  main loop    reads frames, detects motion, records, decides (owns the recorder and engine)
  PersonWorker runs the person detector so a slow check never stalls the camera
  Notifier     sends Telegram messages and the pinned status in the background
  BotPoller    reads Telegram commands; arm/disarm are handed to the main loop
  StallGuard   notices a hung camera (no frames at all) and stops the app with a message
"""

from __future__ import annotations

import itertools
import logging
import os
import queue
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from sentryzero.bot import BotActions, BotPoller, CommandRouter  # BotPoller: imported from here too
from sentryzero.capture import FrameSource
from sentryzero.connection import ConnectionWatch, Outage, WatchedClient
from sentryzero.engine import CheckPerson, EndClip, EventEngine, SendAlert, StartClip
from sentryzero.motion import MotionDetector
from sentryzero.mute import NOT_MUTED_TEXT, mute_ended_text, muted_reply, muted_until_text
from sentryzero.news import NewsLedger, undelivered_stop_line, when_text
from sentryzero.notifier import Notifier
from sentryzero.pairing import PairingCodes
from sentryzero.person import Detection, PersonDetector, draw_detections, to_jpeg
from sentryzero.person_engine import PersonEngine, StatusUpdate, StayEnded
from sentryzero.power import PowerMonitor, PowerReading
from sentryzero.clips import mark_sent
from sentryzero.recorder import ClipRecorder, ClipRecorderLike, open_writer
from sentryzero.settings import Settings
from sentryzero.state import StateStore
from sentryzero.stay_board import StayBoard
from sentryzero.stay_text import (MUTED_CAPTION, left_caption, minutes_between, stay_stop_line, stay_summary,
                                still_in_view_caption, stopped_caption)
from sentryzero.status_report import (DeviceFacts, count, device_lines, hhmm, pinned_text, read_device_facts,
                                    session_lines, stopped_pinned_text)
from sentryzero.still_alive import StatusBoard
from sentryzero.storage import bytes_per_min, make_room, measure, piece_bytes
from sentryzero.storage_notice import StorageGuard, storage_level, storage_text

log = logging.getLogger(__name__)

GB = 10**9
CAMERA_RETRIES = 3
POWER_CHECK_S = 30.0  # how often the battery is read (it changes slowly)

# SentryZero only watches while it's running (no background service, no automatic restart), so the
# owner is told when it stops. (Only a sudden power loss or a hard kill can't be announced.)
STOPPED_TEXT = "📴 SentryZero stopped · not watching"
HUNG_TEXT = "⚠️ Camera stopped delivering frames. Stopped · not watching."
STALL_TIMEOUT_S = 30.0  # no camera frame for this long means the camera has hung
FAST_FLUSH_S = 1.0  # fast stop (the app is being closed): time left for the "stopped" message
FAST_JOIN_S = 0.5  # fast stop: how long to wait for an upload already running
ALIVE_SAVE_S = 30 * 60.0  # with the still-alive message OFF, the last-seen-alive time is saved this often


class StallGuard:
    """Notices a hung camera: when no frame has arrived for timeout_s, calls on_stall once.

    A camera that hangs doesn't report an error: reading the next frame simply never returns,
    so the main loop can't notice. This guard runs in its own thread so it still can.
    """

    def __init__(self, timeout_s: float, on_stall: Callable[[], None], clock: Callable[[], float] = time.monotonic,
                 check_every_s: float = 1.0):
        self.timeout_s = timeout_s
        self._on_stall = on_stall
        self._clock = clock
        self._check_every_s = check_every_s
        self._last: float | None = None
        self._fired = False
        self._stop = threading.Event()

    def alive(self) -> None:
        """The main loop got a frame."""
        self._last = self._clock()

    def check(self) -> bool:
        """One look: True if this call found the camera hung (and called on_stall)."""
        if self._fired or self._last is None or self._clock() - self._last < self.timeout_s:
            return False
        self._fired = True
        self._on_stall()
        return True

    def start(self) -> None:
        self.alive()  # count from now
        self._stop.clear()
        threading.Thread(target=self._loop, name="stall-guard", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self._check_every_s):
            self.check()


class PersonWorker:
    """Runs person detection one frame at a time, in a thread unless threaded=False (tests)."""

    def __init__(self, detector: PersonDetector, threaded: bool = True):
        self._detector = detector
        self._threaded = threaded
        self._busy = False
        self._results: list[tuple[float, list[Detection], np.ndarray]] = []
        self._lock = threading.Lock()
        self._inbox: queue.Queue | None = None
        if threaded:
            self._inbox = queue.Queue(maxsize=1)
            self._thread = threading.Thread(target=self._loop, name="person-worker", daemon=True)
            self._thread.start()

    @property
    def busy(self) -> bool:
        return self._busy

    def submit(self, frame_bgr: np.ndarray, t: float) -> bool:
        if self._busy:
            return False
        self._busy = True
        if self._threaded:
            self._inbox.put((frame_bgr, t))
        else:
            self._detect(frame_bgr, t)
        return True

    def poll(self) -> list[tuple[float, list[Detection], np.ndarray]]:
        with self._lock:
            results, self._results = self._results, []
        return results

    def close(self, timeout_s: float = 10.0) -> None:
        """Stop the thread, waiting up to timeout_s for a person check that's running (0: don't wait)."""
        if self._threaded:
            try:
                self._inbox.put(None, timeout=1.0)
            except queue.Full:
                log.warning("The person check didn't take the stop request")
            self._thread.join(timeout=timeout_s)

    def _loop(self) -> None:
        while (job := self._inbox.get()) is not None:
            self._detect(*job)

    def _detect(self, frame_bgr: np.ndarray, t: float) -> None:
        try:
            detections = self._detector.detect(frame_bgr)
        except Exception:
            log.exception("Person detection failed")
            detections = []
        with self._lock:
            self._results.append((t, detections, frame_bgr))
        self._busy = False


@dataclass(frozen=True)
class ServiceStatus:
    """What the CCTV screen shows while ON."""
    armed: bool
    last_event: tuple[str, str] | None   # (HH:MM:SS, "motion" | "person")
    clips_today: int
    alerts_today: int
    clips_since_start: int = 0
    alerts_since_start: int = 0
    muted_until: str | None = None  # HH:MM the mute ends, while person alerts are held back
    person_mode: bool = False  # recording.trigger is "person"
    stay_min: int | None = None  # minutes since the stay in view started; None: no stay


@dataclass
class _Stay:
    """Person mode: the stay in progress, a person in view (owned by the camera thread)."""
    started_unix: float
    started_hm: str
    last_seen_unix: float  # the last person check that found someone
    pieces: list[str]  # HH:MM each piece started
    key: int
    status_started: bool = False
    last_detections: list = field(default_factory=list)


class Service:
    def __init__(self, settings: Settings, store: StateStore, source: FrameSource, detector: PersonDetector,
                 client, clock: Callable[[], float] = time.monotonic,
                 wallclock: Callable[[], datetime] = datetime.now,
                 power: Callable[[], PowerReading | None] = lambda: None,
                 power_check_s: float = POWER_CHECK_S,
                 disk_usage: Callable = shutil.disk_usage,
                 writer_factory=open_writer, poll_bot: bool = True, threaded_detector: bool = True,
                 sleep: Callable[[float], None] = time.sleep, flush_timeout_s: float = 5.0,
                 recorder: ClipRecorderLike | None = None,
                 stall_timeout_s: float = STALL_TIMEOUT_S, exit_fn: Callable[[int], None] = os._exit,
                 bot_actions: BotActions | None = None, bot_offset: int | None = None,
                 bot_ignore_before: float | None = None,
                 device_facts: Callable[[], DeviceFacts] | None = None,
                 unix_clock: Callable[[], float] = time.time):
        """bot_actions: what Telegram commands act on (the screen app passes its own); default: this
        service. bot_offset: the first Telegram update to read (the app hands over where it stopped).
        device_facts: reads CPU, temperature, Wi-Fi, battery and free storage for /status (default:
        the real readers). unix_clock: Unix time now.
        bot_ignore_before: Unix time; commands sent before it are skipped (the CCTV screen opened then)."""
        self.settings = settings
        self.store = store
        self.source = source
        self._clock = clock
        self._wallclock = wallclock
        self._power = power
        self._power_check_s = power_check_s
        self._power_monitor = PowerMonitor(settings.power.low_battery_pct)
        self._last_power_check: float | None = None
        self._disk_usage = disk_usage
        self._unix_clock = unix_clock
        clips_dir = settings.recording.clips_dir
        self._device_facts = device_facts or (
            lambda: read_device_facts(clips_dir, power=self._power, disk_usage=self._disk_usage,
                                      recording=settings.recording))
        self._sleep = sleep
        self._flush_timeout_s = flush_timeout_s
        self._exit = exit_fn
        self.stall_guard = StallGuard(stall_timeout_s, self._on_stall, clock=clock,
                                      check_every_s=min(1.0, stall_timeout_s / 4))
        self._lock = threading.Lock()

        self.state = store.load()
        s = settings
        self.motion = MotionDetector(s.motion.threshold, s.motion.min_area, s.motion.max_area,
                                     s.motion.warmup_frames)
        self._person_mode = s.recording.trigger == "person"  # record while a person is in view, in pieces
        self.engine: EventEngine | PersonEngine = (
            PersonEngine(s.recording.max_clip_s, s.person.check_interval_s, s.alerts.cooldown_s,
                         s.recording.record_when_disarmed, armed=self.state.armed) if self._person_mode
            else EventEngine(s.recording.post_roll_s, s.recording.max_clip_s, s.person.check_interval_s,
                             s.alerts.cooldown_s, s.recording.record_when_disarmed, armed=self.state.armed))
        self._stay: _Stay | None = None  # (camera thread) person mode: the stay in progress
        self._stay_keys = itertools.count(1)
        self._shutting_down = False  # (camera thread) a stay's final edit and summary wait for "stopped"
        self._stay_end_pending: tuple[_Stay, np.ndarray | None] | None = None  # (stay, frame) waiting for it
        # The CardputerZero passes its HardwareClipRecorder; PCs and webcams use ClipRecorder.
        self.recorder: ClipRecorderLike = recorder if recorder is not None else ClipRecorder(
            s.recording.clips_dir, s.camera.fps, (s.camera.width, s.camera.height), s.recording.pre_roll_s,
            writer_factory=writer_factory, clock=wallclock)
        self.worker = PersonWorker(detector, threaded=threaded_detector)
        # "Record only" passes a client that reaches no phone: queue nothing, mark no clip as sent, and
        # keep no pinned status, no stay status photo or summary, no news and no outage watch (there is
        # no one to tell).
        delivers = getattr(client, "delivers", True)
        self._delivers = delivers
        self._down_counts = (0, 0, 0)  # (under _lock) clips, alerts and dropped when Telegram went unreachable
        self._watch: ConnectionWatch | None = None
        if delivers:
            # Every Telegram call (messages, the pinned status, commands) tells the watch whether Telegram
            # answered. The outage length is judged on the monotonic clock (NTP may step the wall clock).
            self._watch = ConnectionWatch(clock=self._unix_clock, monotonic=self._clock,
                                          on_down=self._on_down, on_back=self._on_back)
            client = WatchedClient(client, self._watch)
        chats = (lambda: list(self.state.chat_ids)) if delivers else (lambda: [])
        self.ledger: NewsLedger | None = NewsLedger(store) if delivers else None
        self._storage_guard: StorageGuard | None = StorageGuard(self.state.storage_told) if delivers else None
        board = StatusBoard(client, store) if delivers else None
        stay_board = StayBoard(client) if delivers else None
        self.notifier = Notifier(client, chats=chats, on_sent=mark_sent, board=board, stay_board=stay_board)
        self._still_alive_min = s.alerts.still_alive_min  # 0: no pinned status message
        self._next_tick: float | None = None  # clock time of the next status / alive save (None: first frame)
        self._status_dirty = threading.Event()  # set() from any thread: update the pinned status now
        self._news_in_flight = False  # the "online" message carrying the saved news is still queued
        self._stop_announced = False  # (under _lock) the stop was announced: no more "alive" after it
        self._stopped_unix: float | None = None  # (under _lock) Unix time of that stop: a stay cut by it ends then
        self.pairing = PairingCodes()
        self.router = CommandRouter(self.pairing, bot_actions or self, now_text=self._hhmmss,
                                    clock=self._wallclock)
        self.poller = (BotPoller(client, self.router, offset=bot_offset, ignore_before=bot_ignore_before)
                       if poll_bot else None)

        self._started = clock()
        self._latest: np.ndarray | None = None
        self._pending_armed: bool | None = None
        self._last_event: tuple[str, str] | None = None  # (HH:MM:SS, "motion" | "person")
        self._clip_started_at: tuple[str, float] | None = None
        self._stop_requested = False
        self._fast_stop = False
        self._day: date = wallclock().date()
        self._clips_today = 0
        self._alerts_today = 0
        self._clips_since_start = 0
        self._alerts_since_start = 0
        # /mute (under _lock): person alerts are held back, and counted, until this Unix time. It lives in
        # state.json too, so it outlasts CCTV OFF and restarts.
        self._muted_until: float | None = self.state.muted_until
        self._held_alerts = 0
        self._held_clips = 0
        self._clip_in_mute = False  # (under _lock) the clip in progress is in the mute's clip count
        self._clip_held = False  # (camera thread) the clip in progress had its person alert held back
        self._clip_alerted = False  # (camera thread) the clip in progress had its person alert sent
        # Set from any thread, handled on the camera thread (it owns the stay): a mute started when none was
        # running (a stay's status says it's paused), and a mute ended (a stay gets a fresh alert).
        self._mute_began = threading.Event()
        self._mute_ended = threading.Event()

    # -- main loop --------------------------------------------------------------------------
    def run(self, max_frames: int | None = None) -> int:
        """Run until max_frames, Ctrl+C, or a camera failure. Returns the exit code."""
        self._reload_mute()
        self._end_mute(self._unix_clock())  # one that ran out while CCTV was OFF ends silently: nothing was held
        self._say_online()
        self._check_storage(delete=False)
        if self.ledger is not None and self._still_alive_min == 0 and self.state.status_messages:
            self.notifier.unpin_old_status()  # STILL-ALIVE MSG OFF: no old status may stay pinned forever
        self.notifier.start()
        if self.poller:
            self.poller.start()
        self.stall_guard.start()
        frames, failures, code = 0, 0, 0
        try:
            while (max_frames is None or frames < max_frames) and not self._stop_requested:
                frame = self.source.read()
                if frame is None:
                    failures += 1
                    if failures >= CAMERA_RETRIES:
                        log.error("The camera stopped delivering frames")
                        self._announce_stop("⚠️ Camera error: no frames. Stopped · not watching.", "camera error")
                        code = 1
                        break
                    self._sleep(1.0)
                    continue
                failures = 0
                frames += 1
                self.stall_guard.alive()
                self._process(frame)
        except KeyboardInterrupt:
            log.info("Stopping (Ctrl+C, or the app was closed)")
        except Exception as exc:  # never die silently: tell the owner
            log.exception("SentryZero stopped because of an error")
            name = type(exc).__name__
            self._announce_stop(f"⚠️ SentryZero error: {name}. Stopped · not watching.", f"error: {name}")
            code = 1
        finally:
            self._shutdown(announce_stop=code == 0)  # an error has already been announced
        return code

    def _process(self, frame: np.ndarray) -> None:
        now = self._clock()
        self._check_mute(self._unix_clock())
        self._stay_mute_changes(frame, now)
        with self._lock:
            self._latest = frame
            pending, self._pending_armed = self._pending_armed, None
        if pending is not None:  # a stay that /disarm ends was cut short: it says CCTV stopped
            self._handle(self.engine.set_armed(pending, now), frame, now, cut=True)
        self._check_power(now)

        m = self.settings.motion
        small = cv2.resize(frame, (m.analysis_width, m.analysis_height))
        motion = self.motion.update(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        self.recorder.push(frame)
        self._handle(self.engine.on_frame(now, motion, self.worker.busy), frame, now)

        for _t, detections, checked_frame in self.worker.poll():
            if detections:
                self._last_event = (self._hhmmss(), "person")
            self._handle(self.engine.on_person(now, detections if self._person_mode else bool(detections)),
                         checked_frame, now, detections)
            if detections and self._stay is not None:
                self._stay.last_seen_unix = self._unix_clock()
                self._stay.last_detections = list(detections)
        self._tick_still_alive(now)  # last: a person alert from this frame is queued before the status

    def _say_online(self) -> None:
        """The "online" message: whether a mute is running, then any news the owner hasn't been told yet."""
        text = f"📷 SentryZero online · {'Armed' if self.engine.armed else 'Disarmed'}"
        with self._lock:
            until = self._muted_until
        muted = muted_until_text(until, self._unix_clock(), tomorrow=True)
        if muted:
            text += f"\n🔕 Muted until {muted} (/unmute to end)"
        if self.ledger is None:
            self.notifier.text(text)
            return
        ledger = self.ledger
        lines = self._keep_news(lambda: ledger.start(self._unix_clock()), [])
        if lines:
            text += "\n" + "\n".join(lines)

        def done(ok: bool) -> None:  # on the notifier thread
            try:
                if ok and lines:
                    ledger.clear(lines)
            finally:
                self._news_in_flight = False

        self._news_in_flight = True
        self.notifier.text(text, on_done=done)

    def _tick_still_alive(self, now: float) -> None:
        """On each frame: the pinned status on the first frame, then every still_alive_min minutes or
        right after a change (_status_dirty). The last-seen-alive time is saved with each one (every
        30 min when the message is OFF). Driven by frames, so a stuck camera stops saying "alive"."""
        if self.ledger is None:
            return
        every_min = self._still_alive_min
        dirty = every_min > 0 and self._status_dirty.is_set()
        if not dirty and self._next_tick is not None and now < self._next_tick:
            return
        ledger = self.ledger
        # Under the lock, so a stop announced from another thread (a hung camera) can't come between the
        # check and the queue: nothing says "alive" after "stopped".
        with self._lock:
            if self._stop_announced:
                return
            self._status_dirty.clear()
            self._next_tick = now + (every_min * 60 if every_min > 0 else ALIVE_SAVE_S)
            unix_now = self._unix_clock()
            self._keep_news(lambda: ledger.alive(unix_now))  # a file write, before the network is involved
            if every_min > 0:
                alive = hhmm(unix_now)
                # status_lines() reads the device (it may take seconds): on the notifier thread, at send time
                self.notifier.status(lambda: pinned_text(self.status_lines(), alive, every_min))

    def _announce_stop(self, text: str, reason: str | None = None) -> None:
        """Tell the owner CCTV stopped. The news is saved first, so "stopped" that never gets out (no
        internet, or a kill right after) is told at the next ON. Then the pinned status says stopped,
        queued after the text, so the "stopped" message goes out before the final edit.

        Only the first call does anything. A hung camera is announced from the StallGuard thread, but
        in the screen app the process lives on, so the stuck read may return and the loop reach its own
        stop; that one must not be told (it couldn't get out, and would be saved as news forever)."""
        with self._lock:
            if self._stop_announced:
                return
            self._stop_announced = True
            held = self._held_alerts
            self._stopped_unix = unix_now = self._unix_clock()
        stay = self._stay  # one read: from the StallGuard thread (a hung camera) the camera thread may end it
        extra = []  # more lines, also kept with the stop news
        if stay is not None:  # stopped during a stay: the person in view
            extra.append(stay_stop_line(stay.started_hm, minutes_between(stay.started_unix, unix_now)))
        if held > 0:  # stopped while muted: what the mute held back
            extra.append(f"While muted: {count(held, 'person alert')} held back (on the device).")
        if extra:
            text += "\n" + "\n".join(extra)
        if self.ledger is None:
            self.notifier.text(text)
            return
        ledger = self.ledger
        hm = hhmm(unix_now)
        lines = [undelivered_stop_line(when_text(unix_now, unix_now), reason)] + extra
        down_since = self._watch.down_since() if self._watch else None  # an outage of 2 min or more
        outage = (None if down_since is None
                  else f"🔌 No connection since {when_text(down_since, unix_now)} until SentryZero stopped.")

        def save() -> None:
            if outage:  # there will be no back-online summary: tell it at the next ON
                ledger.add(outage)
            for line in lines:
                ledger.add(line)
            ledger.end()

        self._keep_news(save)
        self.notifier.text(text, on_done=lambda ok: ok and ledger.clear(lines))
        if self._still_alive_min > 0:
            self.notifier.status(lambda: stopped_pinned_text(hm))  # cheap: it may be rendered at the last moment

    def _keep_news(self, use: Callable, default=None):
        """Run a news ledger read or write. A failure is logged; it never stops CCTV or a message."""
        try:
            return use()
        except Exception:
            log.exception("Couldn't read or save the news in %s", self.store.path)
            return default

    # -- /mute: person alerts held back (health messages are never muted) ------------------------
    def _reload_mute(self) -> None:
        """Before the first frame: a /mute or /unmute the OFF listener answered while CCTV was starting
        is only in state.json (nothing has been held yet, so the counts stay at zero)."""
        try:
            until = self.store.load().muted_until
        except Exception:
            log.exception("Couldn't read the mute from %s", self.store.path)
            return
        with self._lock:
            self._muted_until = until

    def _check_mute(self, unix_now: float) -> None:
        """On each frame: a mute that has run out ends, with one summary to every chat."""
        held = self._end_mute(unix_now)
        if held is not None:
            self.notifier.text(mute_ended_text(*held))

    def _end_mute(self, unix_now: float | None = None) -> tuple[int, int] | None:
        """End the mute (with unix_now: only if it has run out by then). Returns the held (alerts, clips),
        or None if there was none to end. Who ends it is decided under _lock, so /unmute (bot thread) and
        the camera loop racing end it exactly once; the state write follows outside the lock."""
        with self._lock:
            until = self._muted_until
            if until is None or (unix_now is not None and unix_now < until):
                return None
            held = (self._held_alerts, self._held_clips)
            self._muted_until, self._held_alerts, self._held_clips = None, 0, 0
            self._clip_in_mute = False
            # A stay in progress gets a fresh alert and a new status message (on the camera thread). Set with
            # the mute cleared, so a status update never sees "not muted" without it (_update_stay_status).
            self._mute_ended.set()

        def clear(s):
            if s.muted_until == until:  # not a newer /mute saved meanwhile
                s.muted_until = None

        self._save_mute(clear)
        self._status_dirty.set()
        return held

    def _save_mute(self, change: Callable) -> None:
        """Write the mute to state.json. A failure is logged; the mute still works until CCTV stops."""
        try:
            self.store.update(change)
        except Exception:
            log.exception("Couldn't save the mute in %s", self.store.path)

    def _muted(self) -> bool:
        with self._lock:
            return self._muted_until is not None

    # -- Telegram unreachable and back (ConnectionWatch callbacks: on the notifier or bot thread,
    #    never with _lock held; so they may take it, but send nothing while holding it) ---------
    def _on_down(self, start: float) -> None:
        """Telegram stopped answering: remember the counts, so the summary can tell what happened since."""
        with self._lock:
            self._down_counts = (self._clips_since_start, self._alerts_since_start, self.notifier.dropped)

    def _on_back(self, outage: Outage) -> None:
        """Telegram answers again after an outage of 2 min or more: queue one summary (after the messages
        that waited) and update the pinned status at once. Not after a stop: the stop puts the outage in
        the news instead."""
        news = self._news_to_carry()
        text = self._back_online_text(outage, news)
        with self._lock:
            if self._stop_announced:
                return
        ledger = self.ledger
        self.notifier.text(text, on_done=(lambda ok: ok and ledger.clear(news)) if news else None)
        self._status_dirty.set()

    def _back_online_text(self, outage: Outage, news: list[str] | None = None) -> str:
        """The back-online summary: the outage, what happened meanwhile, and the saved news it carries
        (default: _news_to_carry())."""
        with self._lock:
            clips, alerts, dropped = self._down_counts
            clips = self._clips_since_start - clips
            alerts = self._alerts_since_start - alerts
            dropped = self.notifier.dropped - dropped
        minutes = max(0, round((outage.end - outage.start) / 60))  # never negative, even after a clock jump
        lines = [f"🔌 Back online · no connection {hhmm(outage.start)}–{hhmm(outage.end)} ({minutes} min) · "
                 f"meanwhile: {count(clips, 'clip')}, {count(alerts, 'person alert')}"]
        if dropped > 0:  # too old, or pushed out of a full queue; not only clips
            lines.append(f"{count(dropped, 'message')} couldn't be sent in time; any clips are on the device.")
        return "\n".join(lines + (self._news_to_carry() if news is None else news))

    def _news_to_carry(self) -> list[str]:
        """The saved news, unless the "online" message carrying it is still queued (it tells it). After
        that message was dropped as too old, the back-online summary carries the news instead."""
        if self.ledger is None or self._news_in_flight:
            return []
        return self._keep_news(self.ledger.pending, [])

    def _check_storage(self, delete: bool) -> None:
        """Measure the storage; when `delete` and the next piece wouldn't fit, delete the oldest clips. Then
        tell the owner about a new level (never held by /mute; not in record-only mode)."""
        try:
            rec = self.settings.recording
            use = measure(rec.clips_dir, int(rec.storage_limit_gb * GB), int(rec.min_free_gb * GB),
                          disk_usage=self._disk_usage)
            need = piece_bytes(rec)
            level = storage_level(use, need)
            if delete and level == 100:
                # never the clips waiting to be sent, nor the one being recorded (started just before)
                protect = self.notifier.queued_paths()
                current = self.recorder.current_path
                if current is not None:
                    protect.add(current)
                make_room(rec.clips_dir, need, use, protect=protect)
            guard = self._storage_guard
            if guard is None:
                return
            before = guard.told
            send = guard.check(level)
            if level == 0 and before != 0:
                self._save_storage_told(0)
            if send is None:
                return

            def done(ok: bool, level=send) -> None:
                guard.delivered(level, ok)
                if ok:
                    self._save_storage_told(guard.told)

            self.notifier.text(storage_text(use, send, bytes_per_min(rec)), on_done=done)
        except Exception:
            log.exception("Couldn't check storage; recording goes on")

    def _save_storage_told(self, told: int) -> None:
        try:
            self.store.update(lambda s: setattr(s, "storage_told", told))
        except Exception:
            log.exception("Couldn't save the storage level")

    def _handle(self, actions, frame: np.ndarray, now: float, detections=(), cut: bool = False) -> None:
        """Carry out the engine's actions, in order (a stay's StartClip comes before its SendAlert, whose
        snapshot is saved next to the new clip). detections: the person check's, for SendAlert. cut: a stay
        these actions end was cut short by CCTV no longer watching (/disarm), not ended by the person leaving.

        The storage work for a new clip (measuring, maybe deleting the oldest) comes after all of them, so it
        never delays the recording's start or the alert photo, and its message goes out after the alert."""
        storage_due = False
        for action in actions:
            if isinstance(action, StartClip):
                storage_due = True
                self.recorder.start()
                self._count_clip()
                self._clip_held = self._clip_alerted = False
                self._clip_started_at = (self._hhmmss(), now)
                self._last_event = (self._hhmmss(), "person" if self._person_mode else "motion")
                if self._person_mode:
                    self._add_piece()
            elif isinstance(action, CheckPerson):
                self.worker.submit(frame, now)
            elif isinstance(action, SendAlert):
                held = self._count_alert(in_clip=self.engine.recording)
                self._clip_held = self._clip_held or held
                self._clip_alerted = self._clip_alerted or not held
                self._alert(frame, detections, send=not held)
            elif isinstance(action, EndClip):
                path = self.recorder.stop()
                held, self._clip_held = self._clip_held, False  # its alert was held: so is the clip
                alerted, self._clip_alerted = self._clip_alerted, False  # its alert went out: the clip too
                if (path is not None and action.person_seen and self.engine.armed and self._clip_started_at
                        and not held and (alerted or not self._muted())):
                    started, t0 = self._clip_started_at
                    self.notifier.video(path, f"🎞 Clip · {started} · {round(now - t0)}s")
            elif isinstance(action, StatusUpdate):
                self._update_stay_status(action.minutes, frame)
            elif isinstance(action, StayEnded):
                self._stay_ended(frame, cut)
        if storage_due:
            self._check_storage(delete=True)

    def _add_piece(self) -> None:
        """Person mode, a piece started: the first one starts the stay record."""
        hm = self._wallclock().strftime("%H:%M")
        if self._stay is None:
            unix_now = self._unix_clock()
            self._stay = _Stay(started_unix=unix_now, started_hm=hm, last_seen_unix=unix_now, pieces=[],
                               key=next(self._stay_keys))
        self._stay.pieces.append(hm)

    def _status_jpeg(self, frame: np.ndarray) -> bytes:
        """The JPEG for a stay status photo: a sharper frame from the source's main stream if it has one
        (read_sharp, on the camera thread, like these updates), else the normal frame."""
        sharp = getattr(self.source, "read_sharp", None)
        sharp_frame = sharp() if sharp is not None else None
        return to_jpeg(frame if sharp_frame is None else sharp_frame)

    def _update_stay_status(self, minutes: int, frame: np.ndarray | None) -> None:
        """Person mode, every minute once the stay's first piece has ended: a fresh photo in the stay's
        silent status message (the first one sends it). Only while armed and not muted, and not while an
        unmute waits to be handled (_stay_mute_changes): that starts a new status message, and an update now
        would edit the paused one back to "still in view"."""
        stay = self._stay
        if (stay is None or frame is None or not self._delivers or not self.engine.armed or self._muted()
                or self._mute_ended.is_set()):
            return
        self.notifier.stay(stay.key, self._status_jpeg(frame), still_in_view_caption(minutes))
        stay.status_started = True

    def _stay_ended(self, frame: np.ndarray | None, cut: bool = False) -> None:
        """Person mode, the stay is over: its final messages (_send_stay_end). cut: /disarm ended it now. While
        shutting down (always a cut) they wait for "stopped" (_finish_stay), and the stay is kept so "stopped"
        can tell about it."""
        stay = self._stay
        if stay is None:
            return
        if self._shutting_down:
            self._stay_end_pending = (stay, frame)
            return
        self._stay = None
        self._send_stay_end(stay, frame, stopped_unix=self._unix_clock() if cut else None)

    def _send_stay_end(self, stay: _Stay, frame: np.ndarray | None, stopped_unix: float | None = None) -> None:
        """A stay that has a status message gets its final edit (with the latest picture; skipped if there
        is none) and then the silent summary, unless muted. Also after /disarm ended the stay, so the photo
        doesn't go on saying "still in view". A walk-by never had a status message, so it gets neither.

        stopped_unix: CCTV stopped watching at this Unix time (OFF, /disarm, closing the app, a camera error)
        while the person was in view. Then the texts say so, not "Person left", and count to the stop."""
        if not stay.status_started or self._muted():
            return
        cut = stopped_unix is not None
        end_unix = stopped_unix if cut else stay.last_seen_unix
        minutes = minutes_between(stay.started_unix, end_unix)
        end_hm = hhmm(end_unix)
        if frame is not None:
            caption = stopped_caption(end_hm, minutes) if cut else left_caption(end_hm, minutes)
            self.notifier.stay(stay.key, self._status_jpeg(frame), caption)
        self.notifier.text(stay_summary(stay.started_hm, end_hm, minutes, stay.pieces, cut=cut), silent=True)

    def _stay_mute_changes(self, frame: np.ndarray, now: float) -> None:
        """A mute that began or ended (from any thread) while a stay is on. Began: the status message gets one
        last edit, so it doesn't go on saying "still in view". Ended: a fresh alert, with a sound (counted,
        like any alert, also for the engine's one-minute cooldown; its piece is sent like the piece of every
        alert), and a new status message. Past
        the first piece the new one goes out at once, so a stay that ends within the minute still gets its
        final edit and summary; in the first piece it starts when that piece ends, as usual. Items held
        during the mute stay held. Began is handled first, so a mute that began and ended between two
        frames still pauses the old status message."""
        if self._mute_began.is_set():
            self._mute_began.clear()
            stay = self._stay
            if stay is not None and stay.status_started:
                self.notifier.stay(stay.key, self._status_jpeg(frame), MUTED_CAPTION)
        if self._mute_ended.is_set():
            self._mute_ended.clear()
            stay = self._stay
            if stay is not None and self.engine.armed and not self._muted():
                stay.key, stay.status_started = next(self._stay_keys), False
                self._handle([SendAlert()], frame, now, stay.last_detections)
                self.engine.note_alert(now)  # its cooldown, and its piece is sent
                if len(stay.pieces) > 1:  # past the first piece (a status message only ever starts there)
                    self._update_stay_status(minutes_between(stay.started_unix, self._unix_clock()), frame)

    def _check_power(self, now: float) -> None:
        """Battery and USB power: checked on the first frame, then every power_check_s."""
        if self._last_power_check is not None and now - self._last_power_check < self._power_check_s:
            return
        self._last_power_check = now
        for message in self._power_monitor.update(self._power()):
            self.notifier.text(message)

    def _alert(self, frame: np.ndarray, detections: list[Detection], send: bool = True) -> None:
        """Save the person snapshot next to the clip, and send it unless send=False (muted)."""
        jpeg = to_jpeg(draw_detections(frame, detections))
        clip = self.recorder.current_path
        if clip is not None:
            try:
                clip.with_suffix(".jpg").write_bytes(jpeg)
            except OSError:
                log.exception("Couldn't save the snapshot next to %s", clip)
        if send:
            self.notifier.photo(jpeg, f"🚶 Person detected · {self._hhmmss()}")

    def _on_stall(self) -> None:
        """Called by the StallGuard thread when the camera has hung."""
        log.error("No camera frame for %.0f s: the camera has hung", self.stall_guard.timeout_s)
        self._announce_stop(HUNG_TEXT, "camera hung")
        self.notifier.stop(flush_timeout_s=self._flush_timeout_s)
        # The main thread is stuck inside the camera library and can't be stopped politely.
        self._exit(1)

    def _shutdown(self, announce_stop: bool) -> None:
        def say_stopped() -> None:
            if announce_stop:
                self._announce_stop(STOPPED_TEXT)

        self._shutting_down = True  # from here a stay's final edit and summary wait until "stopped" is queued
        steps = [self.stall_guard.stop]  # a slow shutdown (clip upload) isn't a hung camera
        if self._fast_stop:
            # The app is being closed and has ~2 s: "stopped" starts going out now, while the clip
            # is closed, instead of after it.
            steps += [say_stopped, self._finish_stay, lambda: self.notifier.begin_stop(FAST_FLUSH_S, FAST_JOIN_S)]
        steps += [
            # end the clip in progress the normal way, so a clip with a person is still sent
            lambda: self._handle(self.engine.finish(), self._latest, self._clock()),
            lambda: self.recorder.stop() if self.recorder.recording else None,
        ]
        if not self._fast_stop:
            steps += [say_stopped, self._finish_stay]
        steps += [
            lambda: self.poller.stop() if self.poller else None,
            lambda: self.worker.close(0.0 if self._fast_stop else 10.0),
            self.source.close,  # before the uploads: the camera is free sooner, even if they're slow
            self._stop_notifier,
        ]
        for step in steps:  # one failing step must not skip the rest
            try:
                step()
            except Exception:
                log.exception("Error while shutting down")

    def _finish_stay(self) -> None:
        """Shutdown, right after "stopped" was queued: the stay's final edit and summary, which waited for
        it. In a fast stop "stopped" comes before the engine ends the stay, so the stay still in progress is
        finished here (before the notifier begins to stop), and its StayEnded then finds no stay."""
        stay, frame = self._stay_end_pending or (self._stay, self._latest)
        self._stay = self._stay_end_pending = None
        if stay is not None:  # CCTV stopped during it: counted to the stop, as the "stopped" line is
            with self._lock:
                stopped_unix = self._stopped_unix
            if stopped_unix is None:  # not announced (can't happen today): now is the stop
                stopped_unix = self._unix_clock()
            self._send_stay_end(stay, frame, stopped_unix=stopped_unix)

    def discard(self) -> None:
        """Never run (CCTV was switched off while it started): free the camera and the person check
        without any Telegram message."""
        for step in (self.worker.close, self.source.close):
            try:
                step()
            except Exception:
                log.exception("Error while discarding CCTV")

    def _stop_notifier(self) -> None:
        if self._fast_stop:  # the app is being closed: a clip upload mustn't hold it up
            self.notifier.begin_stop(flush_timeout_s=FAST_FLUSH_S, join_timeout_s=FAST_JOIN_S)
            self.notifier.wait_stopped()
        else:  # a queued clip needs longer than a text to upload
            self.notifier.stop(flush_timeout_s=self._flush_timeout_s * (6 if self.notifier.queued_paths() else 1))

    def _hhmmss(self) -> str:
        return self._wallclock().strftime("%H:%M:%S")

    # -- control and status (called from the screen app's main thread) ----------------------
    def request_stop(self, fast: bool = False) -> None:
        """End run() at its next pass, cleanly ("stopped" is announced). fast: the app is closing."""
        if fast:
            self.hurry()
        self._stop_requested = True

    def hurry(self) -> None:
        """The app is being closed (SIGTERM), maybe while a normal stop is already under way: finish
        within the app's last seconds. It only sets values, so it's safe from a signal handler."""
        self._fast_stop = True
        self._stop_requested = True
        self.notifier.hurry()

    def _count_clip(self) -> None:
        """A clip started. Every clip counts as recorded; while muted it is also in the mute's count."""
        with self._lock:
            self._roll_day()
            self._clips_today += 1
            self._clips_since_start += 1
            self._clip_in_mute = self._muted_until is not None
            self._held_clips += self._clip_in_mute

    def _count_alert(self, in_clip: bool) -> bool:
        """A person alert. True while muted: it is held back and counted only for the mute's summary, with
        the clip it belongs to (in_clip: one is recording) if that started before the mute. Otherwise it
        is sent, and counted as a person alert."""
        with self._lock:
            self._roll_day()
            if self._muted_until is None:
                self._alerts_today += 1
                self._alerts_since_start += 1
                return False
            self._held_alerts += 1
            if in_clip and not self._clip_in_mute:  # a clip counts as muted if its alert was held
                self._held_clips += 1
                self._clip_in_mute = True
            return True

    def _roll_day(self) -> None:
        """Today's counters start again at midnight (call with the lock held)."""
        today = self._wallclock().date()
        if today != self._day:
            self._day, self._clips_today, self._alerts_today = today, 0, 0

    def status(self) -> ServiceStatus:
        stay = self._stay  # one read: the camera thread may end it meanwhile
        stay_min = None if stay is None else max(0, round((self._unix_clock() - stay.started_unix) / 60))
        with self._lock:
            self._roll_day()
            return ServiceStatus(self.engine.armed, self._last_event, self._clips_today, self._alerts_today,
                                 self._clips_since_start, self._alerts_since_start,
                                 muted_until_text(self._muted_until, self._unix_clock()),
                                 person_mode=self._person_mode, stay_min=stay_min)

    def latest_frame(self) -> np.ndarray | None:
        with self._lock:
            return self._latest

    def send_photo(self) -> bool:
        """Queue the latest picture for the paired chats. False if there's no picture yet."""
        frame = self.latest_frame()
        if frame is None:
            return False
        self.notifier.photo(to_jpeg(frame), f"📸 Photo · {self._hhmmss()}")
        return True

    # -- BotActions (called from the bot thread) ----------------------------------------------
    def arm(self) -> None:
        self._set_armed(True)

    def disarm(self) -> None:
        self._set_armed(False)

    def _set_armed(self, armed: bool) -> None:
        with self._lock:
            self.state = self.store.update(lambda s: setattr(s, "armed", armed))
            self._pending_armed = armed  # the main loop applies it on the next frame

    def snapshot(self) -> bytes | None:
        with self._lock:
            frame = self._latest
        return None if frame is None else to_jpeg(frame)

    def status_lines(self) -> list[str]:
        uptime = int(self._clock() - self._started)
        with self._lock:
            armed, last = self.state.armed, self._last_event
            clips, alerts = self._clips_since_start, self._alerts_since_start
            muted = muted_until_text(self._muted_until, self._unix_clock(), tomorrow=True)
        return session_lines(armed, uptime, clips, alerts, last) + device_lines(self._device_facts(), muted)

    @property
    def clips_dir(self) -> Path:
        return self.settings.recording.clips_dir

    @property
    def recording_path(self) -> Path | None:
        return self.recorder.current_path

    def status_text(self) -> str:
        return "\n".join(self.status_lines())

    def authorized_chats(self) -> set[int]:
        with self._lock:
            return set(self.state.chat_ids)

    def add_chat(self, chat_id: int) -> None:
        with self._lock:
            def add(s):
                if chat_id not in s.chat_ids:
                    s.chat_ids.append(chat_id)

            self.state = self.store.update(add)

    def mute(self, minutes: int) -> str:
        """Hold back person alerts for `minutes` from now. While muted already, only the end moves (the
        held counts go on); otherwise counting starts from zero."""
        unix_now = self._unix_clock()
        self._check_mute(unix_now)  # one that has just run out ends first, with its own summary
        until = unix_now + minutes * 60
        with self._lock:
            if self._muted_until is None:
                self._held_alerts = self._held_clips = 0
                self._mute_began.set()  # a stay's status message says it's paused (on the camera thread)
            self._muted_until = until
        self._save_mute(lambda s: setattr(s, "muted_until", until))
        self._status_dirty.set()
        return muted_reply(until, unix_now)

    def unmute(self) -> str:
        """End the mute now. The summary is only the reply (the chat that asked)."""
        held = self._end_mute()
        return NOT_MUTED_TEXT if held is None else mute_ended_text(*held)
