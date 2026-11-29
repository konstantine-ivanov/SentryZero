import os
from datetime import datetime
from pathlib import Path

from sentryzero import get_command
from sentryzero.bot import HELP_TEXT, BotPoller, CommandRouter, Reply
from sentryzero.clips import ClipInfo
from sentryzero.get_command import find_recording, get_reply, latest_text, parse_hhmm
from sentryzero.pairing import PairingCodes
from sentryzero.telegram import TelegramError

NOW = datetime(2026, 11, 27, 14, 30)
OWNER = 42


def clip(started, duration_s, path=Path("x.mp4"), size=1000):
    return ClipInfo(path, started, duration_s, size, False, False)


def test_parse_hhmm():
    assert [parse_hhmm(w) for w in ("14:12", "9:05", "25:00", "14:60", "abc", "1412")] == [
        (14, 12), (9, 5), None, None, None, None]


def test_finds_the_piece_covering_the_minute_and_prefers_the_newest():
    a = clip(datetime(2026, 11, 27, 14, 11, 30), 60)
    b = clip(datetime(2026, 11, 27, 14, 11, 55), 60)
    assert find_recording([a, b], 14, 12, NOW) is b
    assert find_recording([a], 14, 14, NOW) is None


def test_a_time_later_than_now_means_yesterday():
    y = clip(datetime(2026, 11, 26, 14, 40, 30), 60)
    assert find_recording([y], 14, 41, NOW) is y


def test_just_after_midnight_finds_yesterday_evening():
    late = clip(datetime(2026, 11, 26, 23, 57, 40), 60)
    assert find_recording([late], 23, 58, datetime(2026, 11, 27, 0, 5)) is late


def test_older_than_24_hours_or_in_the_future_is_not_found():
    old = clip(datetime(2026, 11, 26, 14, 0), 60)
    assert find_recording([old], 14, 0, NOW) is None
    assert find_recording([clip(datetime(2026, 11, 26, 15, 0), 60)], 15, 0, NOW) is not None


def test_latest_text_lists_ten():
    text = latest_text([clip(datetime(2026, 11, 27, 14, i), 60) for i in range(12)], NOW)
    lines = text.splitlines()
    assert lines[0] == "Latest recordings (/get HH:MM sends one):" and len(lines) == 11 and lines[1] == "14:11 · 60s"


def test_latest_text_shows_the_date_for_other_days():
    assert latest_text([clip(datetime(2026, 11, 26, 14, 30), 60)], NOW).splitlines()[1] == "26 Nov 14:30 · 60s"


def make_file(folder, name, started, size=10):
    path = folder / name
    path.write_bytes(b"x" * size)
    t = started.timestamp() + 60
    os.utime(path, (t, t))
    return path


def test_get_reply_texts(tmp_path, monkeypatch):
    assert get_reply(None, [], NOW) == ("Recordings aren't available.", None, "")
    assert get_reply(tmp_path, [], NOW) == ("No recordings on the device.", None, "")
    started = datetime(2026, 11, 27, 14, 11, 30)
    path = make_file(tmp_path, "20261127-141130.mp4", started)
    bad = "Use /get 14:12 for the recording at that time, or /get for the latest."
    assert get_reply(tmp_path, ["soon"], NOW) == (bad, None, "")
    assert get_reply(tmp_path, ["14:12", "x"], NOW) == (bad, None, "")
    assert get_reply(tmp_path, ["9:00"], NOW) == (
        "No recording covers 09:00 in the last 24 hours. /get lists the latest.", None, "")
    assert get_reply(tmp_path, ["14:12"], NOW) == (None, path, "🎞 Recording · 14:11:30 · 60s")
    monkeypatch.setattr(get_command, "MAX_UPLOAD_BYTES", 5)
    assert get_reply(tmp_path, ["14:12"], NOW) == (
        "That recording is too large for Telegram (0 MB). It's on the device: 20261127-141130.mp4", None, "")


class Actions:
    def __init__(self, clips_dir):
        self.clips_dir = clips_dir

    def authorized_chats(self):
        return {OWNER}


def upd(chat, text):
    return {"update_id": 1, "message": {"chat": {"id": chat}, "text": text}}


def test_router_get_sends_the_video(tmp_path):
    path = make_file(tmp_path, "20261127-141130.mp4", datetime(2026, 11, 27, 14, 11, 30))
    r = CommandRouter(PairingCodes(), Actions(tmp_path), clock=lambda: NOW)
    want = [Reply(OWNER, video=path, caption="🎞 Recording · 14:11:30 · 60s")]
    assert r.handle_update(upd(OWNER, "/get 14:12")) == want
    assert r.handle_update(upd(OWNER, "/get@SentryZeroBot 14:12")) == want
    assert r.handle_update(upd(99, "/get 14:12")) == []
    assert "/get – a recording: /get 14:12, or /get for the latest" in HELP_TEXT.split("\n")
    assert HELP_TEXT.split("\n")[5] == "/get – a recording: /get 14:12, or /get for the latest"


def test_router_get_without_clips_dir_attribute():
    class Bare:
        def authorized_chats(self):
            return {OWNER}
    r = CommandRouter(PairingCodes(), Bare(), clock=lambda: NOW)
    assert r.handle_update(upd(OWNER, "/get")) == [Reply(OWNER, text="Recordings aren't available.")]


def test_poller_sends_a_video_reply(tmp_path):
    sent = []

    class Client:
        def send_video(self, chat_id, path, caption=""):
            sent.append((chat_id, path, caption))

    p = BotPoller(Client(), None)
    p._send(Reply(OWNER, video=tmp_path / "a.mp4", caption="c"))
    assert sent == [(OWNER, tmp_path / "a.mp4", "c")]

    class Failing:
        def send_video(self, *a, **k):
            raise OSError("gone")
    BotPoller(Failing(), None)._send(Reply(OWNER, video=tmp_path / "a.mp4"))   # logged, not raised

    class TooBig:
        def send_video(self, *a, **k):
            raise ValueError("big")
    BotPoller(TooBig(), None)._send(Reply(OWNER, video=tmp_path / "a.mp4"))


STILL_MAKING = "That recording is still being made. Try /get again in a minute."


def test_get_reply_refuses_the_clip_being_recorded(tmp_path):
    old = make_file(tmp_path, "20261127-140000.mp4", datetime(2026, 11, 27, 14, 0))
    cur = make_file(tmp_path, "20261127-141130.mp4", datetime(2026, 11, 27, 14, 11, 30))
    assert get_reply(tmp_path, ["14:12"], NOW, recording=cur) == (STILL_MAKING, None, "")
    assert get_reply(tmp_path, ["14:12"], NOW, recording=old)[1] == cur     # another clip is recording
    assert get_reply(tmp_path, [], NOW, recording=cur)[0].startswith("Latest recordings")
    older = make_file(tmp_path, "20261127-141100.mp4", datetime(2026, 11, 27, 14, 11, 0))
    assert get_reply(tmp_path, ["14:12"], NOW, recording=cur) == (STILL_MAKING, None, "")


def test_router_get_refuses_the_clip_being_recorded(tmp_path):
    cur = make_file(tmp_path, "20261127-141130.mp4", datetime(2026, 11, 27, 14, 11, 30))
    actions = Actions(tmp_path)
    actions.recording_path = cur
    r = CommandRouter(PairingCodes(), actions, clock=lambda: NOW)
    assert r.handle_update(upd(OWNER, "/get 14:12")) == [Reply(OWNER, text=STILL_MAKING)]
