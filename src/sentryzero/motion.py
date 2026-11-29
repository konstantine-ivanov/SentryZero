"""Motion detection: compare each small grayscale frame with a slowly learned background."""

from __future__ import annotations

import cv2
import numpy as np


class MotionDetector:
    """Says whether enough of the picture changed compared with the learned "empty scene".

    threshold     how much a pixel must differ (0-255) to count as changed
    min_area      fraction of changed pixels needed to call it motion (0.01 = 1%)
    max_area      more than this changing at once (lights switched on/off) is ignored,
                  and the background is re-learned from the new picture
    warmup_frames frames used only for learning at startup
    alpha         how fast the background adapts (0.05 = slowly)
    confirm_frames  frames in a row that must change before it counts as motion, so one
                  damaged or glitched frame doesn't start a recording
    """

    def __init__(self, threshold: int = 25, min_area: float = 0.01, max_area: float = 0.8,
                 warmup_frames: int = 10, alpha: float = 0.05, confirm_frames: int = 2):
        self.threshold = threshold
        self.min_area = min_area
        self.max_area = max_area
        self.warmup_frames = warmup_frames
        self.alpha = alpha
        self.confirm_frames = confirm_frames
        self.last_ratio = 0.0  # fraction of changed pixels in the last frame (handy for tuning)
        self._background: np.ndarray | None = None
        self._frames_seen = 0
        self._streak = 0  # frames in a row with enough change

    def update(self, gray: np.ndarray) -> bool:
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)  # smooth out sensor noise
        if self._background is None:
            self._background = blurred.astype(np.float32)
            self._frames_seen = 1
            self.last_ratio = 0.0
            return False

        diff = cv2.absdiff(blurred, cv2.convertScaleAbs(self._background))
        self.last_ratio = float(np.count_nonzero(diff > self.threshold)) / diff.size

        if self._frames_seen < self.warmup_frames:
            self._frames_seen += 1
            cv2.accumulateWeighted(blurred, self._background, self.alpha)
            return False

        if self.last_ratio > self.max_area:
            # Almost everything changed at once: lights, auto-exposure jump. Start over.
            self._background = blurred.astype(np.float32)
            self._streak = 0
            return False

        cv2.accumulateWeighted(blurred, self._background, self.alpha)
        self._streak = self._streak + 1 if self.last_ratio >= self.min_area else 0
        return self._streak >= self.confirm_frames
