"""Clip recording with pre-roll: every clip starts a few seconds before the motion did.

Two recorders share one interface (ClipRecorderLike):

- ClipRecorder (PCs, USB webcams): while idle, the last few seconds of frames are kept in
  memory as JPEGs (small). When a clip starts, those frames are written first, then live
  frames follow, encoded by ffmpeg on the CPU.
- HardwareClipRecorder (CardputerZero): the hardware encoder already holds the pre-roll
  (see preroll.py), so this one only opens and closes clip files.
"""

from __future__ import annotations

import collections
import logging
import math
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

import cv2
import numpy as np

from sentryzero.preroll import PreRollOutput

log = logging.getLogger(__name__)


class ClipRecorderLike(Protocol):
    """What the Service needs from a recorder."""

    @property
    def recording(self) -> bool: ...

    @property
    def current_path(self) -> Path | None: ...

    def push(self, frame_bgr: np.ndarray) -> None: ...

    def start(self) -> Path: ...

    def stop(self) -> Path | None: ...


def free_clip_path(clips_dir: Path, now: datetime) -> Path:
    """A clip file name from the time, e.g. 20261126-101500.mp4, with -1, -2... if it's taken."""
    stem = now.strftime("%Y%m%d-%H%M%S")
    path = Path(clips_dir) / f"{stem}.mp4"
    n = 1
    while path.exists():
        path = Path(clips_dir) / f"{stem}-{n}.mp4"
        n += 1
    return path


class VideoWriterLike(Protocol):
    def write(self, frame_bgr: np.ndarray) -> None: ...

    def close(self) -> None: ...


class FfmpegWriter:
    """Pipes raw frames into ffmpeg, which encodes H.264 MP4 (plays inline in Telegram)."""

    def __init__(self, path: Path, fps: float, size: tuple[int, int]):
        w, h = size
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{w}x{h}", "-r", f"{fps}", "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)

    def write(self, frame_bgr: np.ndarray) -> None:
        self._proc.stdin.write(frame_bgr.tobytes())

    def close(self) -> None:
        try:
            self._proc.stdin.close()
        finally:
            code = self._proc.wait(timeout=60)
        if code != 0:
            raise OSError(f"ffmpeg exited with code {code}")


class Cv2Writer:
    """Fallback when ffmpeg isn't installed: OpenCV's own MP4 writer (mp4v codec)."""

    def __init__(self, path: Path, fps: float, size: tuple[int, int]):
        self._writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
        if not self._writer.isOpened():
            raise OSError(f"OpenCV couldn't open {path} for writing")

    def write(self, frame_bgr: np.ndarray) -> None:
        self._writer.write(frame_bgr)

    def close(self) -> None:
        self._writer.release()


def open_writer(path: Path, fps: float, size: tuple[int, int]) -> VideoWriterLike:
    if shutil.which("ffmpeg"):
        return FfmpegWriter(path, fps, size)
    return Cv2Writer(path, fps, size)


class ClipRecorder:
    def __init__(self, clips_dir: Path, fps: float, size: tuple[int, int], pre_roll_s: float,
                 writer_factory: Callable[[Path, float, tuple[int, int]], VideoWriterLike] = open_writer,
                 clock: Callable[[], datetime] = datetime.now):
        self.clips_dir = Path(clips_dir)
        self.fps = fps
        self.size = size  # (width, height)
        self._writer_factory = writer_factory
        self._clock = clock
        self._ring: collections.deque[bytes] = collections.deque(maxlen=max(1, math.ceil(pre_roll_s * fps)))
        self._writer: VideoWriterLike | None = None
        self._failed = False
        self._path: Path | None = None

    @property
    def recording(self) -> bool:
        return self._path is not None

    @property
    def current_path(self) -> Path | None:
        return self._path

    def push(self, frame_bgr: np.ndarray) -> None:
        """Feed every camera frame here. Never raises."""
        try:
            if frame_bgr.shape[1] != self.size[0] or frame_bgr.shape[0] != self.size[1]:
                frame_bgr = cv2.resize(frame_bgr, self.size)
            if self.recording:
                self._write(frame_bgr)
            else:
                ok, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ok:
                    self._ring.append(buf.tobytes())
        except Exception:  # a camera glitch must never stop the service
            log.exception("Couldn't handle a frame")

    def start(self) -> Path:
        """Start a clip: open the file and write the pre-roll frames first. Never raises."""
        self._path = self._free_name()
        self._failed = False
        try:
            self.clips_dir.mkdir(parents=True, exist_ok=True)
            self._writer = self._writer_factory(self._path, self.fps, self.size)
        except Exception:
            log.exception("Couldn't open %s for recording", self._path)
            self._writer, self._failed = None, True
        pre_roll = list(self._ring)
        self._ring.clear()  # a split clip shouldn't repeat frames already saved
        for jpeg in pre_roll:
            self._write(cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR))
        return self._path

    def stop(self) -> Path | None:
        """Finish the clip. Returns its path, or None if not recording or the writer failed."""
        if self._path is None:
            return None
        path, writer = self._path, self._writer
        self._writer = None
        try:
            if writer is not None:
                writer.close()
        except Exception:
            log.exception("Couldn't finish %s", path)
            self._failed = True
        finally:
            self._path = None  # only now: until the file is finished, /get leaves it alone (current_path)
        return None if self._failed else path

    def _write(self, frame_bgr: np.ndarray) -> None:
        if self._failed or self._writer is None:
            return
        try:
            self._writer.write(frame_bgr)
        except Exception:
            log.exception("Writing %s failed; the rest of this clip is skipped", self._path)
            self._failed = True

    def _free_name(self) -> Path:
        return free_clip_path(self.clips_dir, self._clock())


class HardwareClipRecorder:
    """Opens and closes clip files on the hardware encoder's pre-roll buffer (CardputerZero).

    output_factory(path) makes the encoder output that writes one clip file; on the device
    that's picamera.pyav_mp4_output (an MP4 that Telegram plays inline).
    """

    def __init__(self, preroll: PreRollOutput, clips_dir: Path, output_factory: Callable[[Path], object],
                 clock: Callable[[], datetime] = datetime.now):
        self.preroll = preroll
        self.clips_dir = Path(clips_dir)
        self._output_factory = output_factory
        self._clock = clock
        self._path: Path | None = None
        self._failed = False

    @property
    def recording(self) -> bool:
        return self._path is not None

    @property
    def current_path(self) -> Path | None:
        return self._path

    def push(self, frame_bgr: np.ndarray) -> None:
        """Nothing to do: the hardware encoder already gets every camera frame."""

    def start(self) -> Path:
        """Start a clip. Never raises: a failure is logged and the clip is dropped at stop()."""
        self._path = free_clip_path(self.clips_dir, self._clock())
        self._failed = False
        try:
            self.clips_dir.mkdir(parents=True, exist_ok=True)
            self.preroll.open_output(self._output_factory(self._path))
        except Exception:
            log.exception("Couldn't start recording %s", self._path)
            self._failed = True
        return self._path

    def stop(self) -> Path | None:
        """Finish the clip. Returns its path, or None if it failed or the file came out empty."""
        if self._path is None:
            return None
        path = self._path
        try:
            self.preroll.close_output()  # rewrites the MP4 index (faststart): about a second on the device
        except Exception:
            log.exception("Couldn't finish %s", path)
            self._failed = True
        finally:
            self._path = None  # only now: until the file is finished, /get leaves it alone (current_path)
        if self._failed or not path.exists() or path.stat().st_size == 0:
            return None
        return path
