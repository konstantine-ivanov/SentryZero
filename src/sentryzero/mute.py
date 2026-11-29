"""/mute: hold back person alerts for a while (recording and person checks go on), then one summary.

Pure texts and parsing, shared by the CCTV Service and the screen app's OFF-mode listener, so it
must stay light (no OpenCV, no Service).
"""

from __future__ import annotations

import re
from datetime import datetime

from sentryzero.status_report import count, hhmm

MUTE_DEFAULT_MIN = 60
MUTE_MAX_MIN = 1440  # 24 hours

MUTE_USAGE = "Use /mute, /mute 30m or /mute 2h (1 minute to 24 hours)."
UNMUTED_TEXT = "🔔 Unmuted."
NOT_MUTED_TEXT = "Not muted."

_LENGTH = re.compile(r"([0-9]{1,5})(m|min|h)?")


def parse_mute_minutes(arg: str) -> int | None:
    """The mute length in minutes: "" is the default, "30", "30m" and "30min" are minutes, "2h" hours.
    None when it can't be read or is outside 1 minute to 24 hours."""
    arg = arg.strip().lower()
    if not arg:
        return MUTE_DEFAULT_MIN
    match = _LENGTH.fullmatch(arg)
    if match is None:
        return None
    minutes = int(match.group(1)) * (60 if match.group(2) == "h" else 1)
    return minutes if 1 <= minutes <= MUTE_MAX_MIN else None


def _end_text(until: float, now: float) -> str:
    """`HH:MM`, or `tomorrow HH:MM` when the mute ends on another local day than now (a mute lasts at most
    24 hours, so that is always tomorrow)."""
    if datetime.fromtimestamp(until).date() == datetime.fromtimestamp(now).date():
        return hhmm(until)
    return f"tomorrow {hhmm(until)}"


def muted_reply(until: float, now: float) -> str:
    return f"🔕 Muted until {_end_text(until, now)}. Still recording; person alerts are held back. /unmute to end."


def mute_ended_text(alerts: int, clips: int) -> str:
    if alerts == 0 and clips == 0:
        return "🔔 Mute ended · nothing happened while muted."
    return (f"🔔 Mute ended · while muted: {count(alerts, 'person alert')}, {count(clips, 'clip')}. "
            "All on the device (Recorded).")


def muted_until_text(until: float | None, now: float, tomorrow: bool = False) -> str | None:
    """HH:MM the mute ends, while it runs (both Unix times); None when not muted. tomorrow: `tomorrow HH:MM`
    when it ends on the next day (Telegram texts; the CCTV screen has no room for it)."""
    if until is None or now >= until:
        return None
    return _end_text(until, now) if tomorrow else hhmm(until)
