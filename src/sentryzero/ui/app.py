"""The app loop: one screen at a time on a stack, redrawn only when something changed.

Keep this module light: it must not import OpenCV, picamera2 or the CCTV service, so the
menu runs in little memory. Camera screens import those themselves when they open.

Holding ESC makes the launcher send SIGTERM and, 3 s later, SIGKILL; older launcher versions
send SIGINT instead. Both stop the app the same way: the signal only sets a flag here;
the next loop pass stops every screen with fast=True (FAST_STOP_S budget).
"""

from __future__ import annotations

import faulthandler
import logging
import signal
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from sentryzero.ui import keys
from sentryzero.ui.screen import POP, STAY, Nav, Screen, push
from sentryzero.ui.theme import new_frame
from sentryzero.ui.widgets import draw_overlay, draw_toast

log = logging.getLogger(__name__)

FAST_STOP_S = 2.5     # the launcher's SIGKILL comes 3 s after SIGTERM
STOP_WATCHDOG_S = 2.0   # if still alive this long after SIGTERM, dump every thread's stack to stderr
KEY_POLL_S = 0.05
SCREENSHOT_DIR = Path.home() / "Pictures" / "Screenshots"
TOAST_S = 3.0         # how long an error note stays on screen
COVERED_TICK_S = 1.0  # how often a covered screen that keeps watching gets tick()
COVERED_IDLE_CLOSE_S = 60.0   # a help page over a watching screen closes after this long without a key
CLOSING_TEXT = "CLOSING..."   # the centred panel shown once while the app stops


@dataclass
class AppContext:
    """Everything screens share. Tests pass fakes for any of these."""
    settings: Any
    store: Any
    ui_store: Any = None
    health: Any = None
    make_client: Callable | None = None
    camera_factory: Callable | None = None
    detector_factory: Callable | None = None
    cctv: Any = None
    clock: Callable[[], float] = time.monotonic
    wallclock: Callable[[], datetime] = datetime.now
    keyboard_text_mode: Callable[[bool], None] = lambda on: None
    exit_app: Callable[[int], None] = lambda code: None
    show_now: Callable[[], None] = lambda: None   # draw the top screen right away (before a slow step)
    threaded: bool = True
    extra: dict = field(default_factory=dict)


class App:
    def __init__(self, ctx: AppContext, root: Screen, display, keyboard, status: Callable,
                 clock: Callable[[], float] = time.monotonic, screenshot_dir: Path | None = None,
                 arm_watchdog: Callable[[float], None] | None = None):
        self.ctx = ctx
        self._arm_watchdog = arm_watchdog or (
            lambda seconds: faulthandler.dump_traceback_later(seconds, exit=False))
        self._watchdog_armed = False
        self._stop_signal_name = ""
        self._finish_elapsed = 0.0
        self.display = display
        self.keyboard = keyboard
        self._status = status
        self._clock = clock
        self.stack: list[Screen] = [root]
        self.exit_code = 0
        self._dirty = True
        self._dark = False
        self._last_tick = clock()
        self._last_covered_tick = clock()
        self._last_key_time = clock()
        self._stop_requested = False
        self._fast = False
        self._finished = False
        self.toast = ""          # a short note over the screen, e.g. after an error
        self._toast_until = 0.0
        self.overlay = ""        # a note in the middle over a darkened screen, e.g. after fn+J
        self._overlay_until = 0.0
        self._screenshot_dir = screenshot_dir if screenshot_dir is not None else SCREENSHOT_DIR
        self._last_frame = None  # the last picture sent to the screen, for fn+J
        ctx.show_now = self.show_now
        root.enter(ctx)

    @property
    def top(self) -> Screen:
        return self.stack[-1]

    def request_stop(self, fast: bool, code: int = 0) -> None:
        """Safe to call from a signal handler or another thread: only sets flags.

        fast=True also hurries every screen: the SIGTERM may arrive while a screen is in the middle
        of a slow step (holding ESC first presses ESC, and CCTV starts a normal OFF).
        """
        self._fast = self._fast or fast
        self.exit_code = code or self.exit_code
        self._stop_requested = True
        if fast:
            for screen in list(self.stack):
                try:
                    screen.hurry()
                except Exception:  # no logging here: this may run inside a signal handler
                    pass

    def step(self) -> bool:
        """One loop pass. Returns False once the app has finished."""
        if self._finished:
            return False
        if self._stop_requested:
            self._finish(self._fast)
            return False

        # Wait for keys, but never past the top screen's next picture (Test camera at 15 a second).
        until_tick = self.top.tick_interval_s - (self._clock() - self._last_tick)
        for event in self.keyboard.poll(max(0.0, min(KEY_POLL_S, until_tick))):
            self._dirty = True
            self._last_key_time = self._clock()
            try:
                keep_going = self._apply(self._app_key(event) or self.top.on_key(event))
            except Exception as exc:
                keep_going = self._screen_failed(exc)
            if not keep_going:
                self._finish(False)
                return False
            if self._stop_requested:
                self._finish(self._fast)
                return False

        now = self._clock()
        if now - self._last_tick >= self.top.tick_interval_s:
            self._last_tick = now
            try:
                if self.top.tick(now):
                    self._dirty = True
            except Exception as exc:
                self._screen_failed(exc)
            if self.toast and now >= self._toast_until:
                self.toast = ""
                self._dirty = True
            if self.overlay and now >= self._overlay_until:
                self.overlay = ""
                self._dirty = True

        if now - self._last_covered_tick >= COVERED_TICK_S:
            self._last_covered_tick = now
            for screen in self.stack[:-1]:
                if screen.tick_when_covered:
                    try:
                        screen.tick(now)
                    except Exception:
                        log.exception("%s failed while covered", type(screen).__name__)

        if self._idle_help_should_close(now):
            self._apply(POP)

        if self.top.wants_dark:
            if not self._dark:
                self._dark = True
                if not self.display.set_backlight(False):
                    self.display.show(new_frame())      # no backlight switch here: show black
            return True
        if self._dark:
            self._dark = False
            self.display.set_backlight(True)
            self._dirty = True

        if self._dirty:
            try:
                frame = self.top.render(self._status())
            except Exception as exc:
                self._screen_failed(exc)
                frame = new_frame()
            self._last_frame = frame.copy()     # without the toast and the note, for fn+J
            if self.toast:
                draw_toast(frame, self.toast)
            note = self.overlay or self.top.overlay_text()
            if note:
                draw_overlay(frame, note)
            self.display.show(frame)
            self._dirty = False
        return True

    def _idle_help_should_close(self, now: float) -> bool:
        """A help page left open over a watching screen closes by itself, so the screen can go dark."""
        return (self.top.closes_when_idle and now - self._last_key_time >= COVERED_IDLE_CLOSE_S
                and any(screen.tick_when_covered for screen in self.stack[:-1]))

    def _app_key(self, event) -> Nav | None:
        """Keys the app itself handles before the screen: fn+H help, fn+J screenshot."""
        if event.key == keys.SCREENSHOT:
            if self._last_frame is not None and not self.top.wants_dark:
                self._save_screenshot()
                return STAY
            return None
        return self._open_help(event)

    def _save_screenshot(self) -> None:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        try:
            self._screenshot_dir.mkdir(parents=True, exist_ok=True)
            path = self._screenshot_dir / f"sentryzero_{stamp}.png"
            n = 2
            while path.exists():
                path = self._screenshot_dir / f"sentryzero_{stamp}_{n}.png"
                n += 1
            self._last_frame.save(path, "PNG")
            self.overlay = "SCREENSHOT SAVED"
        except OSError:
            log.exception("Couldn't save a screenshot")
            self.overlay = "SCREENSHOT FAILED"
        self._overlay_until = self._clock() + TOAST_S

    def _open_help(self, event) -> Nav | None:
        """fn+H: the help page for the top screen (not while it is dark, and not if it has none)."""
        top = self.top
        if event.key != keys.HELP or top.wants_dark or not top.help_topic:
            return None
        from sentryzero.ui.screens.help import HelpPageScreen

        return push(HelpPageScreen(top.help_topic))

    def show_now(self) -> None:
        """Draw the top screen at once, e.g. "FINISHING..." before CCTV takes seconds to stop."""
        try:
            self.display.show(self.top.render(self._status()))
        except Exception:
            log.exception("Couldn't draw %s", type(self.top).__name__)

    def _screen_failed(self, exc: Exception) -> bool:
        """A screen raised an error: log it, go back one screen, show a short note. Keep running."""
        failed = type(self.top).__name__
        log.error("%s failed", failed, exc_info=exc)
        self.toast = f"ERROR: {type(exc).__name__}"
        self._toast_until = self._clock() + TOAST_S
        if len(self.stack) > 1:
            try:
                self.stack.pop().leave()
            except Exception:
                log.exception("Error while leaving %s", failed)
            self._call(self.top.resume)
        self._dirty = True
        return True

    def _apply(self, nav: Nav) -> bool:
        """Follow a screen's Nav. False means: exit the app."""
        if nav.kind == "stay":
            return True
        if nav.kind == "exit":
            return False
        if nav.kind == "push":
            self._call(self.top.pause)
        if nav.kind in ("pop", "replace"):
            self.stack.pop().leave()
        if nav.kind in ("push", "replace"):
            self.stack.append(nav.screen)
            nav.screen.enter(self.ctx)
        if not self.stack:
            return False
        if nav.kind == "pop":
            self._call(self.top.resume)
        self._last_tick = self._clock()
        if nav.kind == "push":
            self._last_key_time = self._clock()
        self._dirty = True
        return True

    @staticmethod
    def _call(method) -> None:
        try:
            method()
        except Exception:
            log.exception("%s failed", getattr(method, "__qualname__", "pause/resume"))

    def _show_closing(self) -> None:
        """Draw the "CLOSING..." panel once. It must never stop or delay the stop."""
        try:
            self.display.set_backlight(True)       # a dark WATCH screen shows it too
            frame = self._last_frame.copy() if self._last_frame is not None else new_frame()
            draw_overlay(frame, CLOSING_TEXT)      # _last_frame stays clean for screenshots
            self.display.show(frame)
        except Exception:
            log.exception("Couldn't show the closing panel")

    def _finish(self, fast: bool) -> None:
        self._finished = True
        began = self._clock()
        self._show_closing()
        if self._stop_signal_name:
            log.info("Stop signal %s received", self._stop_signal_name)
        for screen in reversed(self.stack):
            started = self._clock()
            try:
                screen.stop(fast)
            except Exception:
                log.exception("Error while stopping %s", type(screen).__name__)
            log.info("Stopped %s in %.2f s", type(screen).__name__, self._clock() - started)
        try:
            self.display.set_backlight(True)
        except Exception:
            log.exception("Couldn't switch the backlight back on")
        self._finish_elapsed = self._clock() - began

    def run(self) -> int:
        def on_stop_signal(signum, frame):
            # Only flags here (no logging: this runs inside a signal handler).
            if not self._watchdog_armed:
                self._watchdog_armed = True
                try:
                    signal_name = signal.Signals(signum).name
                except ValueError:
                    signal_name = str(signum)
                self._stop_signal_name = signal_name
                try:
                    self._arm_watchdog(STOP_WATCHDOG_S)
                except Exception:
                    pass
            self.request_stop(fast=True)

        signal.signal(signal.SIGTERM, on_stop_signal)
        signal.signal(signal.SIGINT, on_stop_signal)   # older launcher versions send SIGINT
        while self.step():
            pass
        log.info("Screens stopped in %.2f s", self._finish_elapsed)
        return self.exit_code


def exit_note(threads=None) -> str:
    """The last line before the app returns: which non-daemon threads would keep it alive."""
    if threads is None:
        threads = threading.enumerate()
    main = threading.main_thread()
    names = [t.name for t in threads if t is not main and not t.daemon and t.is_alive()]
    return "Exiting; still running: " + (", ".join(names) if names else "nothing")


# How the camera is opened again in one session. Task 1's device check: a new Picamera2 each time
# works (5 of 5 reopenings, with the buffers freed on close), so no shared instance is needed.
CAMERA_REOPEN = "new"


def make_camera_factory(settings) -> Callable[[bool], Any]:
    """Test camera's live view: the CardputerZero camera without the video encoder."""
    def open_camera(flip: bool):
        from sentryzero.camera_gate import open_camera_gated
        from sentryzero.picamera import PiCameraSource   # picamera2 loads only when a camera opens

        c, r = settings.camera, settings.recording
        return open_camera_gated(lambda: PiCameraSource(1280, 720, c.fps, c.min_fps, flip, r.pre_roll_s,
                                                        r.bitrate_kbps, encoder=False))
    return open_camera


def make_detector_factory(settings, ui_store) -> Callable[[], Any]:
    """The person model, with the person check % as it is set in Setup right now."""
    def open_detector():
        from sentryzero.person import NanoDetPersonDetector, ensure_model
        from sentryzero.ui_settings import apply_ui_settings

        applied = apply_ui_settings(settings, ui_store.load())
        return NanoDetPersonDetector(ensure_model(settings.person.model_path), applied.person.confidence)
    return open_detector


def make_cctv(settings, store, ui_store):
    """CCTV ON/OFF with the real camera, hardware recorder, person model and Telegram."""
    from sentryzero.cctv_controller import AppBotActions, CctvController

    def build_service(record_only: bool, exit_fn):
        # Loaded only when CCTV switches ON: OpenCV, picamera2 and the CCTV service.
        from sentryzero.person import NanoDetPersonDetector, ensure_model
        from sentryzero.picamera import PiCameraSource, pyav_mp4_output
        from sentryzero.power import read_power
        from sentryzero.recorder import HardwareClipRecorder
        from sentryzero.service import Service
        from sentryzero.telegram import NullTelegramClient, TelegramClient
        from sentryzero.ui_settings import apply_ui_settings

        applied = apply_ui_settings(settings, ui_store.load())
        model = ensure_model(applied.person.model_path)
        # CCTV ON means watching; an old /disarm doesn't carry over
        state = store.update(lambda s: setattr(s, "armed", True))
        cam, rec = applied.camera, applied.recording
        # CAMERA_REOPEN == "new": a new camera object every time CCTV switches ON
        from sentryzero.camera_gate import open_camera_gated

        source = open_camera_gated(lambda: PiCameraSource(cam.width, cam.height, cam.fps, cam.min_fps, cam.flip,
                                                          rec.pre_roll_s, rec.bitrate_kbps))
        try:
            if record_only:
                client, bot = NullTelegramClient(), {"poll_bot": False}
            else:
                client = TelegramClient(state.bot_token)
                bot = {"bot_actions": AppBotActions(cctv, store, settings, ui_store=ui_store), "bot_offset": cctv.bot_offset,
                       "bot_ignore_before": cctv.opened_at}
            return Service(applied, store, source, NanoDetPersonDetector(model, applied.person.confidence), client,
                           recorder=HardwareClipRecorder(source.preroll, rec.clips_dir, pyav_mp4_output),
                           power=read_power, exit_fn=exit_fn, **bot)
        except Exception:
            source.close()
            raise

    def make_off_poller(request):
        """While OFF: listen for /arm (and answer /status) with the saved bot, if there is one."""
        state = store.load()
        if not state.bot_token:
            return None
        from sentryzero.bot import BotPoller, CommandRouter
        from sentryzero.pairing import PairingCodes
        from sentryzero.telegram import TelegramClient

        return BotPoller(TelegramClient(state.bot_token), CommandRouter(PairingCodes(), AppBotActions(cctv, store, settings, ui_store=ui_store)),
                         ignore_before=cctv.opened_at)

    cctv = CctvController(build_service, make_off_poller)
    return cctv


def run_app(settings, store) -> int:
    """Start the screen app on the CardputerZero (the launcher runs `sentryzero app`)."""
    from sentryzero.ui.display import find_framebuffer

    screen = find_framebuffer()
    if screen is None:
        print("The screen app runs on the CardputerZero.")
        return 2
    from sentryzero.telegram import TelegramClient
    from sentryzero.telegram_health import TelegramHealthChecker
    from sentryzero.ui.display import Framebuffer
    from sentryzero.ui.keys import EvdevKeyboard, KeyDecoder, load_symbol_map
    from sentryzero.ui.screens.menu import MenuScreen
    from sentryzero.ui.status import read_top_status
    from sentryzero.ui_settings import UiSettingsStore

    decoder = KeyDecoder(load_symbol_map())
    health = TelegramHealthChecker(store, TelegramClient)
    health.refresh()
    ui_store = UiSettingsStore(settings.state_path.with_name("ui.json"))
    ctx = AppContext(settings=settings, store=store, ui_store=ui_store,
                     health=health, make_client=TelegramClient,
                     camera_factory=make_camera_factory(settings),
                     detector_factory=make_detector_factory(settings, ui_store),
                     cctv=make_cctv(settings, store, ui_store),
                     keyboard_text_mode=lambda on: setattr(decoder, "text_mode", on))
    display = Framebuffer(screen)
    keyboard = EvdevKeyboard(decoder)
    app = App(ctx, MenuScreen(), display, keyboard, status=read_top_status)
    ctx.exit_app = lambda code: app.request_stop(fast=False, code=code)
    try:
        return app.run()
    finally:
        keyboard.close()
        display.close()
