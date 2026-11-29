"""One camera at a time, across the whole app.

The CardputerZero's camera memory only fits one open camera: a second open in the same process
fails ("Cannot allocate memory", or "busy"). Test camera and CCTV open it in background threads,
so a load cancelled with BACK can still hold the camera for a few seconds. Every open goes
through this gate and waits (behind the moving bar) until the previous camera is closed.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

CAMERA_WAIT_S = 15.0          # longer than a camera + model load (~7 s on the device)
_CAMERA = threading.Lock()    # held from a camera's open until its close; any thread may release it


class CameraTaken(RuntimeError):
    """The camera is still held by another part of SentryZero after CAMERA_WAIT_S."""
    busy = True


class GatedCamera:
    """The opened camera; close() also lets the next open through (once)."""

    def __init__(self, camera: Any, release: Callable[[], None]):
        self._camera = camera
        self._release: Callable[[], None] | None = release

    def read(self):
        return self._camera.read()

    def close(self) -> None:
        try:
            self._camera.close()
        finally:
            release, self._release = self._release, None
            if release is not None:
                release()

    def __getattr__(self, name: str) -> Any:   # e.g. preroll for the hardware recorder
        return getattr(self._camera, name)


def open_camera_gated(open_fn: Callable[[], Any], wait_s: float = CAMERA_WAIT_S,
                      lock: threading.Lock = _CAMERA) -> GatedCamera:
    """Wait until no other camera is open, then open one with open_fn()."""
    if not lock.acquire(timeout=wait_s):
        raise CameraTaken("The camera is still in use by SentryZero")
    try:
        camera = open_fn()
    except BaseException:
        lock.release()
        raise
    return GatedCamera(camera, lock.release)
