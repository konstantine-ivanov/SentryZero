"""Loading without freezing: work in a background thread while the screen keeps drawing a moving bar.

Also the plain texts for a camera that won't open. Keep this module light: no OpenCV here.
"""

from __future__ import annotations

import errno
import logging
import threading
from typing import Callable, Generic, TypeVar

from PIL import Image, ImageDraw

from sentryzero.ui import theme
from sentryzero.ui.widgets import draw_text_center

log = logging.getLogger(__name__)

T = TypeVar("T")

LOADING_TICK_S = 0.2   # the bar is redrawn this often while something loads
BAR_W, TRACK_W, SWEEP_S = 60, 120, 1.2


class BackgroundJob(Generic[T]):
    """Runs fn() in a daemon thread (or at once when threaded=False, for tests).

    cancel(release) hands the result to release() as soon as there is one, so a screen that is
    left while loading still closes the camera the load opened.
    """

    def __init__(self, fn: Callable[[], T], threaded: bool = True):
        self._fn = fn
        self._lock = threading.Lock()
        self._done = False
        self._result: T | None = None
        self._error: BaseException | None = None
        self._release: Callable[[T], None] | None = None
        if threaded:
            threading.Thread(target=self._run, name="loading", daemon=True).start()
        else:
            self._run()

    @property
    def done(self) -> bool:
        return self._done

    @property
    def result(self) -> T | None:
        return self._result

    @property
    def error(self) -> BaseException | None:
        return self._error

    def _run(self) -> None:
        try:
            result, error = self._fn(), None
        except BaseException as exc:   # kept for the screen to show
            result, error = None, exc
        with self._lock:
            self._result, self._error, self._done = result, error, True
            release = self._release
        if release is not None and result is not None:
            self._call(release, result)

    def cancel(self, release: Callable[[T], None]) -> None:
        """Nobody wants the result any more: release it now, or when it arrives."""
        with self._lock:
            self._release = release
            done, result = self._done, self._result
        if done and result is not None:
            self._call(release, result)

    def reclaim(self) -> bool:
        """Want the result again after cancel(): True if the job still runs (its result will be kept)."""
        with self._lock:
            if self._done:
                return False
            self._release = None
            return True

    @staticmethod
    def _call(release: Callable[[T], None], result: T) -> None:
        try:
            release(result)
        except Exception:
            log.exception("Couldn't release what a cancelled load opened")


def draw_loading(img: Image.Image, text: str, now: float, y: int = 66) -> None:
    """`text` centred, with a short orange bar sliding back and forth under it."""
    draw_text_center(img, text, y, 13, theme.FG)
    phase = (now % (2 * SWEEP_S)) / SWEEP_S          # 0..2: there and back
    pos = phase if phase <= 1 else 2 - phase
    left = (theme.W - TRACK_W) // 2 + round(pos * (TRACK_W - BAR_W))
    ImageDraw.Draw(img).rectangle((left, y + 20, left + BAR_W - 1, y + 21), fill=theme.ORANGE)


def camera_error_text(exc: BaseException) -> tuple[str, str]:
    """A short title and a hint for a camera that won't open."""
    if getattr(exc, "busy", False):
        return "CAMERA BUSY", "CLOSE OTHER CAMERA APPS"
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, OSError) and seen.errno == errno.ENOMEM:
            return "CAMERA MEMORY FULL", "RESTART THE DEVICE"
        seen = seen.__cause__ or seen.__context__
    return "CAMERA DIDN'T START", "PRESS BACK AND TRY AGAIN"
