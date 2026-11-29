"""/get: send the recording that covers a time, or list the latest recordings.

Light module (no OpenCV): the bot uses it while CCTV is OFF.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from sentryzero.clips import ClipInfo, list_clips
from sentryzero.telegram import MAX_UPLOAD_BYTES

NO_CLIPS_TEXT = "No recordings on the device."
BAD_ARGUMENT_TEXT = "Use /get 14:12 for the recording at that time, or /get for the latest."
NOT_AVAILABLE_TEXT = "Recordings aren't available."
STILL_MAKING_TEXT = "That recording is still being made. Try /get again in a minute."
LIST_HEADER = "Latest recordings (/get HH:MM sends one):"

_HHMM = re.compile(r"(\d{1,2}):(\d{2})")


def parse_hhmm(word: str) -> tuple[int, int] | None:
    m = _HHMM.fullmatch(word.strip())
    if m is None:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def find_recording(clips: list[ClipInfo], hour: int, minute: int, now: datetime) -> ClipInfo | None:
    """The newest clip within 24 h that covers hour:minute, today or else yesterday."""
    today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    times = [t for t in (today, today - timedelta(days=1)) if t <= now]
    best = None
    for clip in clips:
        if now - clip.started > timedelta(hours=24):
            continue
        for t in times:
            if clip.started < t + timedelta(seconds=60) and clip.started + timedelta(seconds=clip.duration_s) >= t:
                if best is None or clip.started > best.started:
                    best = clip
                break
    return best


def _when(started: datetime, now: datetime) -> str:
    if started.date() == now.date():
        return started.strftime("%H:%M")
    return f"{started.day} {started.strftime('%b %H:%M')}"


def latest_text(clips: list[ClipInfo], now: datetime, n: int = 10) -> str:
    lines = [LIST_HEADER]
    lines += [f"{_when(c.started, now)} · {c.duration_s}s" for c in sorted(clips, key=lambda c: c.started, reverse=True)[:n]]
    return "\n".join(lines)


def get_reply(clips_dir: Path | None, words: list[str], now: datetime,
              recording: Path | None = None) -> tuple[str | None, Path | None, str]:
    """(text, video, caption): exactly one of text and video is set."""
    if clips_dir is None:
        return NOT_AVAILABLE_TEXT, None, ""
    if len(words) > 1:
        return BAD_ARGUMENT_TEXT, None, ""
    wanted = None
    if words:
        wanted = parse_hhmm(words[0])
        if wanted is None:
            return BAD_ARGUMENT_TEXT, None, ""
    clips = list_clips(Path(clips_dir))
    if not clips:
        return NO_CLIPS_TEXT, None, ""
    if wanted is None:
        return latest_text(clips, now), None, ""
    clip = find_recording(clips, wanted[0], wanted[1], now)
    if clip is None:
        return (f"No recording covers {wanted[0]:02d}:{wanted[1]:02d} in the last 24 hours. "
                "/get lists the latest."), None, ""
    if recording is not None and clip.path == Path(recording):
        return STILL_MAKING_TEXT, None, ""
    if clip.size > MAX_UPLOAD_BYTES:
        return (f"That recording is too large for Telegram ({clip.size / (1024 * 1024):.0f} MB). "
                f"It's on the device: {clip.path.name}"), None, ""
    return None, clip.path, f"🎞 Recording · {clip.started.strftime('%H:%M:%S')} · {clip.duration_s}s"
