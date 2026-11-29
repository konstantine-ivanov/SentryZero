"""Pre-roll for the hardware encoder: every clip starts a few seconds before the motion did.

The CardputerZero records with its hardware H.264 encoder. That encoder runs all the time and
hands each encoded frame to an "output". PreRollOutput is that output:

- It always keeps the last `pre_roll_s` seconds of encoded video in memory (about 1.5 MB).
- When a clip starts, it writes those seconds into the clip file straight away, then passes
  live frames through until the clip is closed.

Why not picamera2's own CircularOutput2? It works as a delay line: frames reach the file only
once they are pre_roll_s old. Measured on the device, a clip then waits for a keyframe at the
start, and the last pre_roll_s seconds never reach the file when it is closed.

A video file has to start on a keyframe (a full picture; the frames in between only store
changes). The encoder makes one keyframe per second, so a clip starts on the newest keyframe
that is at least pre_roll_s old: between pre_roll_s and pre_roll_s + 1 seconds of pre-roll.

The encoder calls outputframe() from its own thread, so everything shared sits behind one lock.
"""

from __future__ import annotations

import collections
import math
import threading


class PreRollOutput:
    # picamera2's encoder reads these two attributes on its outputs.
    needs_add_stream = True
    needs_pacing = False

    def __init__(self, pre_roll_s: float):
        self.pre_roll_us = int(pre_roll_s * 1_000_000)
        self.recording = False
        self._lock = threading.Lock()
        self._buffer: collections.deque = collections.deque()  # (frame, keyframe, timestamp_us)
        self._streams: list = []  # (encoder_stream, codec_name, kwargs) to give each clip output
        self._output = None  # the clip being written, if any
        self._offset: int | None = None  # timestamp that becomes 0 in the clip file
        self._last_written: int | None = None  # timestamp of the last frame written to any clip

    # -- called by picamera2's encoder ------------------------------------------------------
    def start(self) -> None:
        self.recording = True

    def stop(self) -> None:
        self.recording = False
        self.close_output()

    def _add_stream(self, encoder_stream, codec_name, **kwargs) -> None:
        # A clip output that muxes (PyavOutput) must know the encoder's stream before frames arrive.
        self._streams.append((encoder_stream, codec_name, kwargs))

    def outputframe(self, frame, keyframe=True, timestamp=None, packet=None, audio=False) -> None:
        if audio or timestamp is None:
            return
        with self._lock:
            self._buffer.append((frame, keyframe, timestamp))
            self._trim(timestamp)
            if self._output is not None:
                self._write(frame, keyframe, timestamp)

    # -- called by the recorder ---------------------------------------------------------------
    @property
    def is_open(self) -> bool:
        return self._output is not None

    def open_output(self, output) -> None:
        """Start writing a clip into `output`: the buffered pre-roll at once, then live frames."""
        if self._output is not None:
            raise RuntimeError("A clip is already open; close it first")
        output.start()
        for stream, codec, kwargs in self._streams:
            output._add_stream(stream, codec, **kwargs)
        with self._lock:
            if self._output is not None:
                raise RuntimeError("A clip is already open; close it first")
            frames = list(self._buffer)
            start = 0
            if self._last_written is not None:
                # A clip that follows straight on (split at max_clip_s, or motion again within the
                # pre-roll): begin at the keyframe before the first frame the last clip didn't get,
                # so nothing is lost and the overlap stays under one keyframe interval.
                unwritten = [ts for _, _, ts in frames if ts > self._last_written]
                limit = unwritten[0] if unwritten else math.inf
                keys = [i for i, (_, key, ts) in enumerate(frames) if key and ts <= limit]
                start = keys[-1] if keys else 0
            self._output = output
            self._offset = frames[start][2] if frames else None
            for frame, key, ts in frames[start:]:
                self._write(frame, key, ts)

    def close_output(self) -> None:
        """Finish the current clip (the file is complete when this returns). No-op if none is open."""
        with self._lock:
            output, self._output = self._output, None
        if output is not None:
            output.stop()

    def __len__(self) -> int:
        return len(self._buffer)

    # -- internals (called with the lock held) -----------------------------------------------
    def _trim(self, now: int) -> None:
        # Keep the buffer starting at the newest keyframe that is at least pre_roll old.
        cut = 0
        for i, (_, key, ts) in enumerate(self._buffer):
            if ts > now - self.pre_roll_us:
                break
            if key:
                cut = i
        for _ in range(cut):
            self._buffer.popleft()
        while self._buffer and not self._buffer[0][1]:  # a clip can only start on a keyframe
            self._buffer.popleft()

    def _write(self, frame, keyframe: bool, ts: int) -> None:
        if self._offset is None:
            if not keyframe:
                return  # opened before any keyframe arrived: wait for one
            self._offset = ts
        self._output.outputframe(frame, keyframe, ts - self._offset)
        self._last_written = ts
