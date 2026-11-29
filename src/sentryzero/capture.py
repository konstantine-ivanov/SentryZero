"""Frame sources: where camera frames come from.

OpenCVCapture covers PC webcams and USB webcams. The CardputerZero's built-in camera
(picamera2) gets its own FrameSource in Plan 2.
"""

from __future__ import annotations

import time
from typing import Callable, Protocol

import cv2
import numpy as np


class FrameSource(Protocol):
    def read(self) -> np.ndarray | None:
        """Return the next BGR frame, or None if the camera failed to deliver one."""

    def close(self) -> None: ...


class OpenCVCapture:
    def __init__(self, device: int | str, width: int, height: int, fps: float,
                 open_fn: Callable = cv2.VideoCapture, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.width = width
        self.height = height
        self.interval = 1.0 / fps
        self._sleep = sleep
        self._clock = clock
        self._last_read: float | None = None
        self._last_good: np.ndarray | None = None
        self._cap = open_fn(device)
        if _backend(self._cap) == "V4L2":
            # Linux USB webcams usually manage only 5-10 fps at 720p uncompressed, but full speed
            # as MJPG. The format must be chosen before the size.
            self._cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self._cap.set(cv2.CAP_PROP_FPS, fps)

    def read(self) -> np.ndarray | None:
        # Don't deliver frames faster than the configured fps.
        if self._last_read is not None:
            wait = self._last_read + self.interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_read = self._clock()

        if not self._cap.isOpened():
            return None
        ok, frame = self._cap.read()
        retries = 0
        while ok and frame is not None and is_cut_short(frame) and retries < DAMAGED_RETRIES:
            ok, frame = self._cap.read()
            retries += 1
        if not ok or frame is None:
            return None
        if is_cut_short(frame) and self._last_good is not None:
            return self._last_good  # better a repeated frame than a gray flash and false motion
        if frame.shape[1] != self.width or frame.shape[0] != self.height:
            frame = cv2.resize(frame, (self.width, self.height))
        self._last_good = frame
        return frame

    def close(self) -> None:
        self._cap.release()


DAMAGED_RETRIES = 2


def is_cut_short(frame_bgr: np.ndarray) -> bool:
    """True for a webcam MJPG frame that lost data on the way over USB.

    The JPEG decoder fills whatever is missing, always the bottom part, with exactly 128 gray,
    so the last row comes out as one flat 128. Real images practically never do.
    """
    return bool((frame_bgr[-1] == 128).all())


def _backend(cap) -> str:
    try:
        return cap.getBackendName()
    except cv2.error:  # the camera didn't open; read() reports that
        return ""
