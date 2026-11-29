"""CCTV ON and OFF for the screen app.

ON runs the CCTV Service (camera, recording, person alerts) in a thread. OFF keeps only a light
Telegram listener, so /arm from the phone can switch CCTV on while the CCTV screen is open.
Telegram commands arrive on other threads; they become requests that the CCTV screen carries out
on the main thread.

Keep this module light: it must not import OpenCV or the Service (they load only when ON).
"""

from __future__ import annotations

import gc
import logging
import threading
import time
from typing import TYPE_CHECKING, Callable

from sentryzero.bot import NOT_READY_TEXT
from sentryzero.mute import NOT_MUTED_TEXT, UNMUTED_TEXT, muted_reply, muted_until_text
from sentryzero.status_report import device_lines, read_device_facts

if TYPE_CHECKING:
    import numpy as np

    from sentryzero.bot import BotPoller
    from sentryzero.service import Service, ServiceStatus
    from sentryzero.settings import Settings
    from sentryzero.state import StateStore
    from sentryzero.ui_settings import UiSettingsStore

log = logging.getLogger(__name__)

FAST_JOIN_S = 2.0      # the app has 2.5 s in all once the launcher sends SIGTERM (FAST_STOP_S)
NORMAL_JOIN_S = 120.0  # a normal OFF finishes the clip in progress and may upload it
JOIN_STEP_S = 0.1      # a stop that's waiting checks this often whether the app is being closed
OFF_TEXT = "Watching is off"
SNAP_OFF_TEXT = "Watching is off."


class CctvController:
    def __init__(self, build_service: Callable[[bool, Callable[[int], None]], "Service"],
                 make_off_poller: Callable[[Callable[[str], None]], "BotPoller | None"],
                 threaded: bool = True, wallclock: Callable[[], float] = time.time):
        """build_service(record_only, exit_fn) makes a ready Service; exit_fn is what the Service calls
        when the camera hangs. make_off_poller(request) makes the OFF-mode Telegram listener, or None
        without a bot token. threaded=False runs the Service inline (tests)."""
        self._build_service = build_service
        self._make_off_poller = make_off_poller
        self._threaded = threaded
        self._wallclock = wallclock
        self.opened_at: float | None = None  # Unix time the CCTV screen opened: older phone commands are skipped
        self._hurry_at: float | None = None
        self.is_on = False
        self.starting = False      # threaded ON: the Service is being built (camera, model) in the background
        self._start_error: BaseException | None = None
        self._stop_fast = False
        self.record_only = False
        self.hung = False
        self.service: "Service | None" = None
        self.bot_offset: int | None = None   # where the OFF listener stopped; the ON service goes on from here
        self._thread: threading.Thread | None = None
        self._poller: "BotPoller | None" = None
        self._closing = False
        self._stop_asked = False
        self._requests: list[str] = []
        self._lock = threading.Lock()

    # -- the CCTV screen opens and closes -----------------------------------------------------
    def open(self) -> None:
        """Start listening for phone commands; ones sent before now are dropped."""
        self._closing = False
        self.hung = False
        self._hurry_at = None
        self._start_error = None          # a failure from an earlier visit isn't this visit's news
        self.opened_at = self._wallclock()
        self._listen()

    def hurry(self) -> None:
        """The app is being closed (the launcher sent SIGTERM): a stop that's under way finishes fast,
        and switch_off stops waiting FAST_JOIN_S from now. It only sets values, so it's safe to call
        from a signal handler."""
        self._hurry_at = time.monotonic()
        service = self.service
        if service is not None:
            self._stop_asked = True
            service.hurry()

    def close(self, fast: bool) -> None:
        self._closing = True
        self.switch_off(fast)
        self._stop_listening()

    # -- ON and OFF (main thread) -------------------------------------------------------------
    def switch_on(self, record_only: bool = False) -> None:
        """Start CCTV. Threaded: returns at once, `starting` is True until the Service is built, and a
        failure is kept for take_start_error(). Not threaded (tests): raises what build_service raises.
        Either way CCTV stays OFF when it couldn't start."""
        if self.is_on or self.starting:
            return
        self._stop_listening()
        self._stop_asked = self._stop_fast = False
        self._start_error = None
        if self._threaded:
            self.starting = True
            self._thread = threading.Thread(target=self._start_and_run, args=(record_only,), name="cctv",
                                            daemon=True)
            self._thread.start()
            return
        try:
            service = self._build_service(record_only, self._on_exit)
        except Exception:
            if not self._closing:
                self._listen()
            raise
        self.service, self.is_on, self.record_only = service, True, record_only
        self._run(service)

    def switch_off(self, fast: bool = False) -> None:
        """Stop CCTV: the clip in progress is finished and "stopped" is announced. While it is still
        starting, the start is waited for and then stopped."""
        with self._lock:
            service, starting = self.service, self.starting
            self._stop_asked, self._stop_fast = True, fast
        if service is None and not starting:
            return
        if service is not None:
            try:
                service.request_stop(fast)
            except Exception:
                log.exception("Couldn't ask CCTV to stop")
        if self._thread is not None:
            self._wait_for(self._thread, FAST_JOIN_S if fast or self.hung else NORMAL_JOIN_S)
            if self._thread.is_alive():
                log.warning("CCTV is still stopping; leaving it to finish in the background")
            self._thread = None
        self.service, self.is_on, self.record_only, self.starting = None, False, False, False
        del service
        gc.collect()   # the Service sits in reference cycles: free its camera buffers before the next ON
        if not self._closing:
            self._listen()

    def _wait_for(self, thread: threading.Thread, limit_s: float) -> None:
        """Join in short steps, so a hurry() (SIGTERM) during a long normal stop cuts the wait."""
        deadline = time.monotonic() + limit_s
        while thread.is_alive():
            hurry_at = self._hurry_at
            if hurry_at is not None:
                deadline = min(deadline, hurry_at + FAST_JOIN_S)
            left = deadline - time.monotonic()
            if left <= 0:
                return
            thread.join(min(JOIN_STEP_S, left))

    def _start_and_run(self, record_only: bool) -> None:
        """The CCTV thread when threaded: build the Service (slow: camera, model), then run it."""
        try:
            service = self._build_service(record_only, self._on_exit)
        except Exception as exc:
            log.exception("CCTV didn't start")
            with self._lock:
                self._start_error, self.starting = exc, False
            return
        with self._lock:
            stop_now, fast = self._stop_asked, self._stop_fast
            if not stop_now:           # a start that was told to stop never shows as ON
                self.service, self.is_on, self.record_only = service, True, record_only
            self.starting = False
        if stop_now:                   # OFF or BACK came while it was starting: free the camera, say nothing
            try:
                service.discard()
            except Exception:
                log.exception("Couldn't discard a cancelled CCTV start")
            return
        if self._hurry_at is not None:
            try:
                service.hurry()
            except Exception:
                log.exception("Couldn't hurry CCTV")
        self._run(service)

    def take_start_error(self) -> BaseException | None:
        """Why the last threaded start failed, once (main thread; listening resumes then)."""
        with self._lock:
            error, self._start_error = self._start_error, None
        if error is not None and not (self._closing or self.starting or self.is_on):
            self._listen()
        return error

    def _run(self, service: "Service") -> None:
        try:
            service.run()
        except Exception:
            log.exception("CCTV stopped because of an error")
        if not self._stop_asked:      # it ended by itself (camera gone...): let the screen switch OFF
            self.request("off")

    def _on_exit(self, code: int) -> None:
        """The Service's exit_fn: the camera hung. The CCTV screen reports it and closes the app."""
        log.error("CCTV camera hung (code %s)", code)
        self.hung = True

    # -- while ON -------------------------------------------------------------------------------
    def status(self) -> "ServiceStatus | None":
        return self.service.status() if self.service is not None else None

    def latest_frame(self) -> "np.ndarray | None":
        return self.service.latest_frame() if self.service is not None else None

    def photo(self) -> bool:
        return self.service.send_photo() if self.service is not None else False

    # -- requests from bot threads --------------------------------------------------------------
    def request(self, command: str) -> None:
        """"on" or "off", from any thread. The CCTV screen's tick carries them out."""
        with self._lock:
            self._requests.append(command)

    def take_requests(self) -> list[str]:
        with self._lock:
            requests, self._requests = self._requests, []
        return requests

    # -- the OFF-mode listener ---------------------------------------------------------------------
    def _listen(self) -> None:
        if self._poller is not None:
            return
        try:
            poller = self._make_off_poller(self.request)
        except Exception:
            log.exception("Couldn't start listening for Telegram commands")
            return
        if poller is None:
            return
        with self._lock:
            self._poller = poller
        if self._threaded:   # skipping old commands is a network call: keep the screen responsive
            threading.Thread(target=self._skip_then_start, args=(poller,), name="cctv-listen", daemon=True).start()
        else:
            self._skip_then_start(poller)

    def _skip_then_start(self, poller: "BotPoller") -> None:
        poller.skip_pending()
        with self._lock:              # don't start one that was stopped meanwhile (CCTV switched ON)
            if self._poller is poller:
                poller.start()

    def _stop_listening(self) -> None:
        with self._lock:
            poller, self._poller = self._poller, None
        if poller is not None:
            poller.stop()
            self.bot_offset = poller.offset


class AppBotActions:
    """Telegram commands in the screen app: /arm and /disarm switch CCTV like the ON/OFF button.
    /mute and /unmute go to the running Service, or while OFF straight to state.json."""

    def __init__(self, controller: CctvController, store: "StateStore | None",
                 settings: "Settings | None" = None, unix_clock: Callable[[], float] = time.time,
                 ui_store: "UiSettingsStore | None" = None):
        self._controller = controller
        self._ui_store = ui_store
        self._store = store
        self._settings = settings
        self._unix_clock = unix_clock

    def arm(self) -> None:
        self._controller.request("on")

    def disarm(self) -> None:
        self._controller.request("off")

    def snapshot(self) -> bytes | None:
        frame = self._controller.latest_frame()
        if frame is None:
            return None
        from sentryzero.person import to_jpeg   # OpenCV: only needed (and loaded) while ON

        return to_jpeg(frame)

    @property
    def snap_unavailable_text(self) -> str:
        return NOT_READY_TEXT if self._controller.is_on else SNAP_OFF_TEXT

    @property
    def clips_dir(self) -> "Path | None":
        return None if self._settings is None else self._settings.recording.clips_dir

    @property
    def recording_path(self) -> "Path | None":
        service = self._controller.service
        return None if service is None else service.recording_path

    def status_text(self) -> str:
        service = self._controller.service
        if service is not None:
            return service.status_text()
        if self._settings is None:
            return OFF_TEXT
        muted = (muted_until_text(self._store.load().muted_until, self._unix_clock(), tomorrow=True)
                 if self._store else None)
        recording = self._settings.recording
        if self._ui_store is not None:
            from sentryzero.ui_settings import apply_ui_settings

            recording = apply_ui_settings(self._settings, self._ui_store.load()).recording
        facts = read_device_facts(recording.clips_dir, recording=recording)
        return "\n".join([OFF_TEXT, *device_lines(facts, muted)])

    def authorized_chats(self) -> set[int]:
        return set(self._store.load().chat_ids)

    def add_chat(self, chat_id: int) -> None:
        def add(s):
            if chat_id not in s.chat_ids:
                s.chat_ids.append(chat_id)

        self._store.update(add)

    def mute(self, minutes: int) -> str:
        service = self._controller.service
        if service is not None:
            return service.mute(minutes)
        now = self._unix_clock()
        until = now + minutes * 60   # the next ON picks it up from state.json
        self._store.update(lambda s: setattr(s, "muted_until", until))
        return muted_reply(until, now)

    def unmute(self) -> str:
        service = self._controller.service
        if service is not None:
            return service.unmute()
        now, was_muted = self._unix_clock(), []

        def end(s):
            if s.muted_until is not None:
                was_muted.append(now < s.muted_until)   # one that ran out while OFF just goes
                s.muted_until = None

        self._store.update(end)
        return UNMUTED_TEXT if any(was_muted) else NOT_MUTED_TEXT
