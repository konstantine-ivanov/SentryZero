"""The CardputerZero's built-in camera (Sony IMX219), through picamera2.

The camera gives two streams at once:
- main (1280x720 by default) goes straight to the hardware H.264 encoder, which records clips
  through PreRollOutput (preroll.py). Python never touches these frames, so recording costs
  almost no CPU.
- lores (640x360) is what Python reads: motion, person checks and snapshots all use it.

Hardware facts measured on a real CardputerZero (2026-11-26) behind the constants below:
- The default 1920x1080 sensor mode is a crop of the middle of the picture. The 1640x1232
  mode shows the whole view at the same speed: FULL_VIEW_SENSOR_SIZE.
- The camera is mounted upside down in the case: CAMERA_MOUNTED_UPSIDE_DOWN.
- The camera delivers only 5/6 of the frame rate it's asked for (ask 15, get 12.5), probably a
  clock mistake in the camera setup. We measure the real rate at start and correct for it.
- Only one program can use the camera at a time (the official Camera app counts), and the
  camera memory is small: open it once per process.

picamera2, libcamera and PyAV come with the CardputerZero's OS and aren't on PCs, so they are
only imported inside the default factory functions. Tests pass fakes instead.
"""

from __future__ import annotations

import gc
import logging
import statistics
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from sentryzero.preroll import PreRollOutput

log = logging.getLogger(__name__)

FULL_VIEW_SENSOR_SIZE = (1640, 1232)
LORES_WIDTH = 640
CAMERA_MOUNTED_UPSIDE_DOWN = True
CALIBRATION_FRAMES = 16
_SKIP_FRAMES = 4  # the first frames after start can arrive unevenly

BUSY_TEXT = ("The camera is busy or missing. Close any other camera app (or another SentryZero), "
             "or check the camera cable.")
START_TEXT = "The camera opened but couldn't start."


class CameraError(RuntimeError):
    """The camera couldn't be opened (busy=True: in use, or missing) or couldn't start (busy=False)."""

    def __init__(self, message: str, busy: bool = False):
        super().__init__(message)
        self.busy = busy


def lores_size(width: int, height: int) -> tuple[int, int]:
    """Size of the low-res stream: 640 wide with the main stream's shape (never bigger than main)."""
    if width <= LORES_WIDTH:
        return width, height
    return LORES_WIDTH, 2 * round(LORES_WIDTH * height / width / 2)


def frame_rate_scale(timestamps_ns: list[int], fps: float) -> float:
    """How much slower the camera runs than asked: 1.2 means it delivers 15 fps as 12.5."""
    if len(timestamps_ns) < 3:
        return 1.0
    gap_us = statistics.median(b - a for a, b in zip(timestamps_ns, timestamps_ns[1:])) / 1000
    scale = gap_us / (1e6 / fps)
    if abs(scale - 1.0) <= 0.05:
        return 1.0
    return min(max(scale, 0.5), 2.0)


def frame_duration_limits(fps: float, min_fps: float, scale: float) -> tuple[int, int]:
    """Shortest and longest frame time in µs to ask for, corrected by `scale`.

    The longest one lets the camera expose longer (and slow down to min_fps) in the dark.
    """
    return round(1e6 / fps / scale), round(1e6 / min_fps / scale)


def pyav_mp4_output(path: Path):
    """Encoder output for one clip: an MP4 with its index at the front, so Telegram plays it inline."""
    from picamera2.outputs import PyavOutput

    return PyavOutput(str(path), options={"movflags": "faststart"})


def _default_picamera():
    from picamera2 import Picamera2

    return Picamera2()


def _default_encoder(bitrate: int, iperiod: int):
    from picamera2.encoders import H264Encoder

    # repeat=True puts the stream headers before every keyframe, so a clip can start at any keyframe.
    return H264Encoder(bitrate=bitrate, iperiod=iperiod, repeat=True)


def _default_transform(rotate_180: bool):
    from libcamera import Transform

    return Transform(hflip=int(rotate_180), vflip=int(rotate_180))


def _default_output_wrapper(preroll: PreRollOutput):
    """picamera2's encoder only accepts subclasses of its own Output class, so wrap PreRollOutput.

    The wrapper just forwards what the encoder calls. (PreRollOutput itself doesn't inherit from
    Output so that it can be tested on a PC without picamera2.)
    """
    from picamera2.outputs import Output

    class PreRollForPicamera2(Output):
        def __init__(self):
            super().__init__()
            self.needs_add_stream = True

        def start(self):
            super().start()
            preroll.start()

        def stop(self):
            super().stop()
            preroll.stop()

        def _add_stream(self, encoder_stream, codec_name, **kwargs):
            preroll._add_stream(encoder_stream, codec_name, **kwargs)

        def outputframe(self, frame, keyframe=True, timestamp=None, packet=None, audio=False):
            preroll.outputframe(frame, keyframe, timestamp, packet, audio)

    return PreRollForPicamera2()


class PiCameraSource:
    """A FrameSource for the CardputerZero camera. read() gives the low-res stream as BGR."""

    def __init__(self, width: int, height: int, fps: float, min_fps: float, flip: bool,
                 pre_roll_s: float, bitrate_kbps: int,
                 picamera_factory: Callable[[], object] | None = None,
                 encoder_factory: Callable[[int, int], object] | None = None,
                 transform_factory: Callable[[bool], object] | None = None,
                 output_wrapper: Callable[[PreRollOutput], object] | None = None,
                 encoder: bool = True, keep_open: bool = False):
        """encoder=False: preview only (Test camera), no recording, no pre-roll buffer.
        keep_open=True: close() stops the camera but keeps the Picamera2 object for reuse."""
        self.keep_open = keep_open
        self._encoder = encoder
        self.preroll: PreRollOutput | None = None
        picamera_factory = picamera_factory or _default_picamera
        encoder_factory = encoder_factory or _default_encoder
        transform_factory = transform_factory or _default_transform
        output_wrapper = output_wrapper or _default_output_wrapper
        self.frame_rate_scale = 1.0
        try:
            self._cam = picamera_factory()
        except Exception as exc:
            raise CameraError(f"{BUSY_TEXT} ({exc})", busy=True) from exc
        try:
            frame_us = round(1e6 / fps)
            config = self._cam.create_video_configuration(
                main={"size": (width, height), "format": "YUV420"},
                lores={"size": lores_size(width, height), "format": "YUV420"},
                sensor={"output_size": FULL_VIEW_SENSOR_SIZE},
                transform=transform_factory(CAMERA_MOUNTED_UPSIDE_DOWN != flip),
                # A fixed frame time while we measure, so a dark room (longer exposures) can't
                # fool the frame rate measurement.
                controls={"FrameDurationLimits": (frame_us, frame_us)},
            )
            self._cam.configure(config)
            if encoder:
                self.preroll = PreRollOutput(pre_roll_s)
                self._cam.start_recording(encoder_factory(bitrate_kbps * 1000, max(1, round(fps))),
                                          output_wrapper(self.preroll))
            else:
                self._cam.start()
            self._calibrate(fps, min_fps)
        except Exception as exc:
            self.close()
            raise CameraError(f"{START_TEXT} ({exc})", busy=False) from exc

    def _calibrate(self, fps: float, min_fps: float) -> None:
        stamps = []
        for _ in range(CALIBRATION_FRAMES + _SKIP_FRAMES):
            request = self._cam.capture_request()
            try:
                stamps.append(request.get_metadata()["SensorTimestamp"])
            finally:
                request.release()  # give the buffer straight back to the camera
        self.frame_rate_scale = frame_rate_scale(stamps[_SKIP_FRAMES:], fps)
        self._cam.set_controls({"FrameDurationLimits": frame_duration_limits(fps, min_fps, self.frame_rate_scale)})
        if self.frame_rate_scale != 1.0:
            log.info("Camera asked for %.1f fps but delivers %.1f; correcting", fps, fps / self.frame_rate_scale)

    def read(self) -> np.ndarray | None:
        cam = self._cam
        if cam is None:     # closed
            return None
        try:
            # libcamera's YUV420 stores the U plane before V ("I420"). Careful: OpenCV's
            # COLOR_YUV420p2BGR expects V first and would swap the colours.
            return cv2.cvtColor(cam.capture_array("lores"), cv2.COLOR_YUV2BGR_I420)
        except Exception:
            log.exception("Couldn't read a frame from the camera")
            return None

    def read_sharp(self) -> np.ndarray | None:
        """A BGR frame from the full-size "main" stream (also while a clip records), for the status photos.
        Slower than read() (~130 ms on the device); None if closed or the grab fails."""
        cam = self._cam
        if cam is None:     # closed
            return None
        try:
            # Main is YUV420 like lores, so the same U-before-V order applies (see read()).
            return cv2.cvtColor(cam.capture_array("main"), cv2.COLOR_YUV2BGR_I420)
        except Exception:
            log.exception("Couldn't read a sharp frame from the camera")
            return None

    def close(self) -> None:
        cam = self._cam
        if cam is None:     # already closed
            return
        steps = [cam.stop_recording if self._encoder else cam.stop]
        if not self.keep_open:
            steps.append(cam.close)
        for step in steps:
            try:
                step()
            except Exception:
                log.exception("Error while closing the camera")
        step = steps = None
        if not self.keep_open:
            # Let go of the camera object, then free its buffers now: opening the camera again in
            # this process fails with "Cannot allocate memory" while the old ones linger (measured
            # on the device, where the check also dropped every reference before collecting).
            self._cam = cam = None
            gc.collect()
