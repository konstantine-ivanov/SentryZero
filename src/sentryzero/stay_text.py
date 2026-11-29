"""The texts of a person's stay: the status photo's captions, the summary and the stop line.

Light (no cv2, numpy, picamera2 or service): the bot and the screen app may use it while CCTV is OFF.
"""

from __future__ import annotations

MUTED_CAPTION = "🔕 Muted · updates paused"
MAX_LISTED = 20  # a summary with more pieces gives only the first and last


def minutes_between(a: float, b: float) -> int:
    """Whole minutes from Unix time a to b: rounded, never negative (even after a clock jump)."""
    return max(0, round((b - a) / 60))


def still_in_view_caption(minutes: int) -> str:
    return f"🚶 Person still in view · {minutes} min"


def left_caption(left_hm: str, minutes: int) -> str:
    return f"🚶 Person left {left_hm} · {minutes} min"


def stopped_caption(stop_hm: str, minutes: int) -> str:
    """The final edit when CCTV stopped (OFF, /disarm, closing the app, a camera error) during the stay:
    the person didn't leave, so it doesn't say so. minutes: to the stop."""
    return f"📴 Stopped {stop_hm} · person in view {minutes} min"


def stay_summary(start_hm: str, end_hm: str, minutes: int, pieces: list[str], cut: bool = False) -> str:
    """The silent message when a stay with a status photo ends. pieces: HH:MM each piece started.
    end_hm: when the person left, or with cut (CCTV stopped during the stay) when it stopped."""
    first, last = (pieces[0], pieces[-1]) if pieces else (start_hm, start_hm)
    recorded = (" ".join(pieces) if 0 < len(pieces) <= MAX_LISTED
                else f"{first}–{last}, one file per minute")
    stay = (f"🚶 Person in view · {start_hm}–{end_hm} ({minutes} min), until watching stopped" if cut
            else f"🚶 Person left · {start_hm}–{end_hm} ({minutes} min)")
    return (f"{stay}\n"
            f"Recorded: {recorded}\n"
            f"/get {first} sends one")


def stay_stop_line(start_hm: str, minutes: int) -> str:
    """Added to "stopped" (and its stop news) when CCTV stops during a stay."""
    return f"A person was in view from {start_hm} ({minutes} min, on the device)."
