import subprocess
import sys
from datetime import datetime

import pytest

from sentryzero.mute import (MUTE_DEFAULT_MIN, MUTE_MAX_MIN, MUTE_USAGE, NOT_MUTED_TEXT, UNMUTED_TEXT,
                           mute_ended_text, muted_reply, muted_until_text, parse_mute_minutes)

T0 = datetime(2026, 11, 19, 14, 32, 5).timestamp()


@pytest.mark.parametrize("arg, minutes", [("", 60), ("30", 30), ("30m", 30), ("90min", 90), ("2h", 120),
                                          ("1440", 1440), ("0", None), ("25h", None), ("3d", None), ("abc", None)])
def test_parse_mute_minutes(arg, minutes):
    assert parse_mute_minutes(arg) == minutes


@pytest.mark.parametrize("arg, minutes", [("1", 1), ("1m", 1), ("24h", 1440), ("2H", 120), (" 45M ", 45),
                                          ("1441", None), ("0h", None), ("-5", None), ("1.5h", None),
                                          ("h", None), ("99999999999999999999", None)])
def test_parse_mute_minutes_edges(arg, minutes):
    assert parse_mute_minutes(arg) == minutes


def test_limits_and_fixed_texts():
    assert (MUTE_DEFAULT_MIN, MUTE_MAX_MIN) == (60, 1440)
    assert MUTE_USAGE == "Use /mute, /mute 30m or /mute 2h (1 minute to 24 hours)."
    assert UNMUTED_TEXT == "🔔 Unmuted."
    assert NOT_MUTED_TEXT == "Not muted."


def test_muted_reply():
    assert muted_reply(T0 + 3600, T0) == "🔕 Muted until 15:32. Still recording; person alerts are held back. /unmute to end."


def test_muted_reply_says_tomorrow_when_the_mute_ends_on_the_next_day():
    # /mute 24h: without "tomorrow" the end time would look like now
    assert muted_reply(T0 + 24 * 3600, T0) == ("🔕 Muted until tomorrow 14:32. Still recording; person alerts "
                                               "are held back. /unmute to end.")
    late = datetime(2026, 11, 19, 23, 30).timestamp()
    assert muted_reply(late + 3600, late).startswith("🔕 Muted until tomorrow 00:30.")


def test_mute_ended_text():
    assert mute_ended_text(4, 6) == "🔔 Mute ended · while muted: 4 person alerts, 6 clips. All on the device (Recorded)."
    assert mute_ended_text(1, 1) == "🔔 Mute ended · while muted: 1 person alert, 1 clip. All on the device (Recorded)."
    assert mute_ended_text(0, 2) == "🔔 Mute ended · while muted: 0 person alerts, 2 clips. All on the device (Recorded)."
    assert mute_ended_text(0, 0) == "🔔 Mute ended · nothing happened while muted."


def test_muted_until_text_only_while_the_mute_runs():
    assert muted_until_text(T0 + 3600, T0) == "15:32"
    assert muted_until_text(T0 + 3600, T0 + 3599) == "15:32"
    assert muted_until_text(T0 + 3600, T0 + 3600) is None              # it has run out
    assert muted_until_text(None, T0) is None


def test_muted_until_text_for_telegram_says_tomorrow_on_the_next_day():
    assert muted_until_text(T0 + 3600, T0, tomorrow=True) == "15:32"
    assert muted_until_text(T0 + 24 * 3600, T0, tomorrow=True) == "tomorrow 14:32"
    assert muted_until_text(T0 + 24 * 3600, T0) == "14:32"                # the CCTV screen has no room
    assert muted_until_text(None, T0, tomorrow=True) is None


def test_mute_module_stays_light():
    # The OFF-mode listener (screen app) uses it: no OpenCV and no Service.
    code = ("import sys; import sentryzero.mute;"
            "print(any(m in sys.modules for m in ('cv2', 'numpy', 'picamera2', 'sentryzero.service')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False"
