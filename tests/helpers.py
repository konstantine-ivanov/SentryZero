"""Shared test utilities: synthetic frames, and stand-ins for picamera2's encoder and outputs."""

import numpy as np


def noise_gray(h: int, w: int, base: int = 100, amp: int = 5, seed: int = 0) -> np.ndarray:
    """A uint8 grayscale frame: flat `base` level with +/- `amp` random noise."""
    rng = np.random.default_rng(seed)
    noise = rng.integers(-amp, amp + 1, size=(h, w))
    return np.clip(base + noise, 0, 255).astype(np.uint8)


def with_square(img: np.ndarray, x: int, y: int, size: int, value) -> np.ndarray:
    """Return a copy of `img` with a filled `size`x`size` square at (x, y)."""
    out = img.copy()
    out[y:y + size, x:x + size] = value
    return out


class FakeEncoder:
    """Stands in for picamera2's H.264 encoder: frame n is b"n", a keyframe every `gop` frames."""

    def __init__(self, output, fps=15, gop=15):
        self.output, self.fps, self.gop, self.n, self.t = output, fps, gop, 0, 0.0

    def run(self, seconds, fps=None):
        fps = fps or self.fps
        for _ in range(round(seconds * fps)):
            self.output.outputframe(str(self.n).encode(), self.n % self.gop == 0, round(self.t))
            self.n += 1
            self.t += 1e6 / fps


class FakeOut:
    def __init__(self):
        self.started = self.stopped = False
        self.streams, self.frames = [], []

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def _add_stream(self, stream, codec, **kwargs):
        self.streams.append((stream, codec, kwargs))

    def outputframe(self, frame, keyframe=True, timestamp=None, packet=None, audio=False):
        self.frames.append((frame, keyframe, timestamp))
