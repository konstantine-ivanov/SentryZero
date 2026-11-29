"""Did a person move? A pure rule on person boxes (no cv2, numpy, picamera2 or service)."""

from __future__ import annotations

from typing import Sequence

MOVE_SHIFT = 0.25    # centre shift, as a fraction of the previous box's height
MOVE_RESIZE = 0.25   # width or height change, as a fraction


def _centre(b) -> tuple[float, float]:
    return (b.x1 + b.x2) / 2, (b.y1 + b.y2) / 2


def moved(prev: Sequence, cur: Sequence, shift: float = MOVE_SHIFT, resize: float = MOVE_RESIZE) -> bool:
    """True if any current box moved or changed size against the previous box with the nearest centre."""
    if not prev or not cur:
        return False
    for c in cur:
        cx, cy = _centre(c)
        p = min(prev, key=lambda q: (_centre(q)[0] - cx) ** 2 + (_centre(q)[1] - cy) ** 2)
        px, py = _centre(p)
        ph, pw = p.y2 - p.y1, p.x2 - p.x1
        if ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5 > shift * ph:
            return True
        if ph > 0 and abs((c.y2 - c.y1) / ph - 1) > resize:
            return True
        if pw > 0 and abs((c.x2 - c.x1) / pw - 1) > resize:
            return True
    return False
