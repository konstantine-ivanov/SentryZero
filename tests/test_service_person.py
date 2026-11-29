"""The Service in person mode (recording.trigger = "person"): stays, alerts, piece videos, and the
stay's status photo and summary."""

import threading
import time

import cv2
import numpy as np
from datetime import datetime

from test_service import (OWNER, STOPPED, UNDELIVERED_STOP, Clock, FakeClient, FakeDetector, FakeSource, HookSource,
                          blank, event_frames, make_service, offline_source, state_of, texts, with_square)

from sentryzero.connection import WatchedClient
from sentryzero.person import Detection
from sentryzero.person_engine import StatusUpdate
from sentryzero.stay_text import MUTED_CAPTION
from sentryzero.telegram import TelegramError

# The test Clock moves 1/15 s on every call, and the Service calls it twice per frame (the frame's
# own time and the stall guard), so one frame is 2/15 s: 7.5 frames per second of service time.
FRAMES_PER_S = 7.5
SECONDS_PER_FRAME = 1 / FRAMES_PER_S
SQUARE = Detection(200, 100, 360, 260, 0.9)  # what FakeDetector finds on with_square()
ALERT = (OWNER, "🚶 Person detected · 14:32:05")
BASE_UNIX = datetime(2026, 11, 19, 14, 32, 5).timestamp()  # the tests' wall clock, as Unix time


def frames_for(seconds: float) -> int:
    return round(seconds * FRAMES_PER_S)


def stay_frames(n: int, after_s: float = 35.0) -> list:
    """20 blank frames, n with the square (a person), then blank ones for after_s (more than the 30 s
    a stay lasts after the last person found)."""
    return [blank() for _ in range(20)] + [with_square() for _ in range(n)] + [blank() for _ in range(frames_for(after_s))]


def person_service(tmp_path, frames, **kw):
    return make_service(tmp_path, frames, recording=dict(trigger="person"), **kw)


def clips(tmp_path):
    return sorted((tmp_path / "clips").glob("*.mp4"))


def loud_photos(client):
    """The photos sent with a sound (alerts), not the silent status photo."""
    return [p for p, silent in zip(client.photos, client.photo_silent) if not silent]


def silent_texts(client):
    return [text for (_, text), silent in zip(client.messages, client.silent) if silent]


class Settled(FakeSource):
    """Waits (up to 2 s) before each frame until the notifier has sent everything queued. A stay photo
    still in the queue is replaced by the stay's next one, so this keeps a slow notifier thread from
    merging two of them in a test. Then calls hooks[n]() just before delivering frame n (1-based), like
    a command arriving."""

    def __init__(self, frames, svc, hooks=None):
        super().__init__(frames)
        self.svc, self.hooks, self.n = svc, dict(hooks or {}), 0

    def read(self):
        deadline = time.monotonic() + 2.0
        while self.svc.notifier._queue and time.monotonic() < deadline:
            time.sleep(0.002)
        self.n += 1
        if self.n in self.hooks:
            self.hooks[self.n]()
        return super().read()


class OrderedClient(FakeClient):
    """Also notes the order the photos and videos went out in."""

    def __init__(self):
        super().__init__()
        self.sent = []

    def send_photo(self, chat_id, jpeg, caption="", silent=False):
        self.sent.append("silent photo" if silent else "photo")
        return super().send_photo(chat_id, jpeg, caption, silent)

    def send_video(self, chat_id, path, caption=""):
        self.sent.append("video")
        return super().send_video(chat_id, path, caption)


class LogClient(FakeClient):
    """Also keeps every text sent and every stay photo edit (its caption) in one list, in order."""

    def __init__(self):
        super().__init__()
        self.log = []

    def send_message(self, chat_id, text, silent=False):
        result = super().send_message(chat_id, text, silent)
        self.log.append(text)
        return result

    def edit_message_media(self, chat_id, message_id, jpeg, caption=""):
        super().edit_message_media(chat_id, message_id, jpeg, caption)
        self.log.append(caption)


def settled_service(tmp_path, frames, moving_unix=False, **kw):
    """person_service() fed through Settled. moving_unix: Unix time moves with the service clock (from
    the tests' 14:32:05), so a stay's length in minutes and the time it ended can be checked."""
    clock = Clock()
    if moving_unix:
        kw["unix_clock"] = lambda: BASE_UNIX + clock.t
    svc, client = person_service(tmp_path, [], clock=clock, **kw)
    svc.source = Settled(frames, svc)
    return svc, client


class StayWatch(FakeSource):
    """Notes the Service's stay record just before delivering each frame in `at` (1-based)."""

    def __init__(self, frames, svc, at):
        super().__init__(frames)
        self.svc, self.at, self.n, self.seen = svc, set(at), 0, {}

    def read(self):
        self.n += 1
        if self.n in self.at:
            self.seen[self.n] = self.svc._stay
        return super().read()


def test_person_mode_ignores_motion_without_a_person(tmp_path):
    frames = event_frames()
    svc, client = person_service(tmp_path, frames, detector=FakeDetector(sees_people=False))
    assert svc.run(max_frames=len(frames)) == 0
    assert clips(tmp_path) == []
    assert client.photos == [] and client.videos == []


def test_a_walk_by_gets_the_alert_and_the_video(tmp_path):
    frames = stay_frames(30)
    svc, client = person_service(tmp_path, frames)
    assert svc.run(max_frames=len(frames)) == 0
    assert svc._clock.t >= (50 * SECONDS_PER_FRAME) + 34  # the square's last frame, then 34 s and more
    assert client.photos == [(OWNER, "🚶 Person detected · 14:32:05")]
    assert len(client.videos) == 1
    found = clips(tmp_path)
    assert len(found) == 1 and found[0].with_suffix(".jpg").exists()
    assert client.videos[0][1] == found[0]


def test_a_person_sitting_still_keeps_the_recording_going(tmp_path):
    n = frames_for(130)  # the square stays put: no motion after it appears
    frames = stay_frames(n)
    svc, client = person_service(tmp_path, [])
    # 100 frames (about 13 s) after the person left the stay is still on, in its third piece; by the
    # last frame it has ended by itself (30 s after the last person found), not by the shutdown
    mid, last = 20 + n + 100, len(frames)
    svc.source = watch = StayWatch(frames, svc, at=(mid, last))
    assert svc.run(max_frames=len(frames)) == 0
    assert svc._clock.t >= 130 + 34  # the run covered the 130 s stay and the 30 s after it

    assert len(clips(tmp_path)) >= 3
    assert loud_photos(client) == [ALERT]  # the stay's status photo (Task 11) is silent
    assert len(client.videos) == 1  # the first piece; the others didn't move
    # the test wall clock stands still, so the later pieces are named ...-1.mp4, ...-2.mp4
    assert client.videos[0][1] == tmp_path / "clips" / "20261119-143205.mp4"

    stay = watch.seen[mid]
    assert stay is not None and stay.key == 1 and stay.started_hm == "14:32"
    assert stay.pieces == ["14:32", "14:32", "14:32"]
    assert stay.last_detections == [SQUARE]
    assert watch.seen[last] is None  # the stay ended by itself


def test_status_shows_person_mode_and_the_stay(tmp_path):
    frames = stay_frames(30)
    seen = []
    svc, _ = person_service(tmp_path, [])
    svc.source = HookSource(frames, at=60, hook=lambda: seen.append(svc.status()))  # mid-stay
    assert svc.run(max_frames=len(frames)) == 0
    assert seen[0].person_mode is True and seen[0].stay_min == 0
    after = svc.status()
    assert after.person_mode is True and after.stay_min is None

    motion_svc, _ = make_service(tmp_path / "motion", [])
    assert motion_svc.status().person_mode is False and motion_svc.status().stay_min is None


# -- the stay's status photo and summary (Task 11) ----------------------------------------------

def test_a_long_stay_gets_one_silent_status_photo_edited_every_minute(tmp_path):
    # The square is in view for 140 s: the person was last found about 139.7 s after the stay began
    # (2 min, at 14:34), and the stay ends 30 s later, in its third piece.
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames, moving_unix=True, client=OrderedClient())
    assert svc.run(max_frames=len(frames)) == 0

    assert loud_photos(client) == [ALERT]
    assert [cap for (_, cap), silent in zip(client.photos, client.photo_silent) if silent] == [
        "🚶 Person still in view · 1 min"]
    assert client.sent == ["photo", "video", "silent photo"]  # the status photo comes after the first video
    status_id = 500 + len(client.photos)  # the last photo sent
    assert client.media_edits == [(OWNER, status_id, "🚶 Person still in view · 2 min"),
                                  (OWNER, status_id, "🚶 Person left 14:34 · 2 min")]
    assert silent_texts(client) == [
        "🚶 Person left · 14:32–14:34 (2 min)\nRecorded: 14:32 14:32 14:32\n/get 14:32 sends one"]
    assert client.messages[-1] == (OWNER, "📴 SentryZero stopped · not watching")  # the stay ended before it
    assert svc._stay is None


class SharpSettled(Settled):
    """Settled, with read_sharp() like PiCameraSource's: a frame of another size, or None (a failed grab)."""

    def __init__(self, frames, svc, sharp):
        super().__init__(frames, svc)
        self.sharp = sharp

    def read_sharp(self):
        return self.sharp


def jpeg_size(jpeg):
    h, w = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR).shape[:2]
    return w, h


def test_status_photo_uses_the_sharper_frame_when_the_source_has_one(tmp_path):
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames, moving_unix=True, client=OrderedClient())
    svc.source = SharpSettled(frames, svc, np.zeros((240, 320, 3), np.uint8))
    assert svc.run(max_frames=len(frames)) == 0

    status = [jpeg for jpeg, silent in zip(client.photo_jpegs, client.photo_silent) if silent]
    loud = [jpeg for jpeg, silent in zip(client.photo_jpegs, client.photo_silent) if not silent]
    assert [jpeg_size(j) for j in status] == [(320, 240)]
    assert [jpeg_size(j) for j in client.media_jpegs] == [(320, 240)] * 2  # "2 min" and the final edit
    assert [jpeg_size(j) for j in loud] == [(640, 480)]  # the alert photo keeps the normal frame


def test_status_photo_falls_back_to_the_normal_frame_when_the_sharp_grab_fails(tmp_path):
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames, moving_unix=True, client=OrderedClient())
    svc.source = SharpSettled(frames, svc, None)
    assert svc.run(max_frames=len(frames)) == 0

    assert len(client.media_jpegs) == 2
    assert {jpeg_size(j) for j in client.photo_jpegs + client.media_jpegs} == {(640, 480)}


def test_the_alert_photo_is_never_edited(tmp_path):
    frames = stay_frames(frames_for(70))  # outlasts its first piece: a status photo, then its final edit
    svc, client = settled_service(tmp_path, frames)
    assert svc.run(max_frames=len(frames)) == 0
    alert_id = 501 + client.photos.index(ALERT)
    status_id = 501 + client.photo_silent.index(True)
    edited = [message_id for _, message_id, _ in client.media_edits]
    assert edited and alert_id not in edited
    assert set(edited) == {status_id}


def test_a_walk_by_gets_no_status_and_no_summary(tmp_path):
    frames = stay_frames(30)
    svc, client = settled_service(tmp_path, frames)
    assert svc.run(max_frames=len(frames)) == 0
    assert loud_photos(client) == [ALERT] and len(client.videos) == 1
    assert True not in client.photo_silent and client.media_edits == [] and silent_texts(client) == []


def test_record_only_person_mode_records_and_sends_nothing(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    frames = stay_frames(frames_for(140))
    svc, _ = person_service(tmp_path, frames, client=NullTelegramClient())
    queued = []
    append = svc.notifier._append
    svc.notifier._append = lambda item: (queued.append(item), append(item))[1]
    assert svc.run(max_frames=len(frames)) == 0
    assert len(clips(tmp_path)) >= 3 and not list((tmp_path / "clips").glob("*.sent"))
    assert queued and [item for item in queued if item.pending] == []  # nothing for any chat
    assert [item for item in queued if item.kind == "stay" or item.silent] == []  # no status photo, no summary


def test_the_stay_photos_go_through_the_watched_client(tmp_path):
    from sentryzero.telegram import NullTelegramClient

    svc, _ = person_service(tmp_path, [])
    assert isinstance(svc.notifier._stay_board._client, WatchedClient)
    svc, _ = person_service(tmp_path / "record-only", [], client=NullTelegramClient())
    assert svc.notifier._stay_board is None


# -- mute and stop during a stay (Task 12) ------------------------------------------------------

AFTER_STATUS = 20 + frames_for(70)  # 70 s into the stay: its first piece has ended and the status photo is out
UNMUTE_AT = 20 + frames_for(80)  # 80 s into the stay
STAY_LINE = "A person was in view from 14:32 (0 min, on the device)."  # the tests' Unix clock stands still
LEFT = "🚶 Person left 14:32 · 0 min"  # the status photo's final edit
SUMMARY_START = "🚶 Person left · 14:32–14:32 (0 min)\n"
STOPPED_EDIT = "📴 Stopped 14:32 · person in view 0 min"  # the final edit when CCTV stopped during the stay
STOPPED_SUMMARY_START = "🚶 Person in view · 14:32–14:32 (0 min), until watching stopped\n"


def test_mute_during_a_stay_pauses_the_status_once(tmp_path):
    # In view for 140 s: muted at 70 s, so the 2-minute update and the end of the stay come while muted.
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames)
    svc.source.hooks[AFTER_STATUS] = lambda: svc.mute(30)
    assert svc.run(max_frames=len(frames)) == 0

    assert client.photo_silent.count(True) == 1
    status_id = 501 + client.photo_silent.index(True)
    assert client.media_edits == [(OWNER, status_id, MUTED_CAPTION)]  # once, and no stay edit after it
    assert silent_texts(client) == []  # no summary while muted
    assert loud_photos(client) == [ALERT]


def test_unmute_during_a_stay_sends_a_fresh_alert_and_a_new_status(tmp_path):
    # In view for 140 s: muted at 70 s, unmuted at 80 s; the next status update is due at 2 min.
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames)
    svc.source.hooks.update({AFTER_STATUS: lambda: svc.mute(30), UNMUTE_AT: svc.unmute})
    assert svc.run(max_frames=len(frames)) == 0

    assert loud_photos(client) == [ALERT, ALERT]  # a fresh alert, with a sound
    first, second = [501 + i for i, silent in enumerate(client.photo_silent) if silent]
    assert second != first  # a new status message, not an edit of the paused one
    assert client.media_edits == [(OWNER, first, MUTED_CAPTION),
                                  (OWNER, second, "🚶 Person still in view · 2 min"), (OWNER, second, LEFT)]
    assert [text.startswith(SUMMARY_START) for text in silent_texts(client)] == [True]
    assert svc.status().alerts_since_start == 2  # the fresh alert is counted


def test_unmute_late_in_a_stay_starts_the_new_status_at_once(tmp_path):
    # In view until 85 s: muted at 70 s, unmuted at 80 s, and the stay ends about 115 s in, before the next
    # status update (2 min). The new status photo goes out at the unmute, so it still gets its end.
    frames = stay_frames(frames_for(85))
    svc, client = settled_service(tmp_path, frames, moving_unix=True)
    svc.source.hooks.update({AFTER_STATUS: lambda: svc.mute(30), UNMUTE_AT: svc.unmute})
    assert svc.run(max_frames=len(frames)) == 0

    assert loud_photos(client) == [ALERT, ALERT]
    statuses = [(501 + i, caption) for i, ((_, caption), silent) in enumerate(zip(client.photos, client.photo_silent))
                if silent]
    assert [caption for _, caption in statuses] == ["🚶 Person still in view · 1 min"] * 2
    (first, _), (second, _) = statuses
    assert client.media_edits == [(OWNER, first, MUTED_CAPTION), (OWNER, second, "🚶 Person left 14:33 · 1 min")]
    assert silent_texts(client) == [
        "🚶 Person left · 14:32–14:33 (1 min)\nRecorded: 14:32 14:32\n/get 14:32 sends one"]


def test_unmute_in_the_first_piece_starts_the_status_as_usual(tmp_path):
    # Muted at 20 s and unmuted at 30 s, in the first piece: the fresh alert goes out at once, the status
    # photo only when the first piece ends (60 s).
    frames = stay_frames(frames_for(70))
    svc, client = settled_service(tmp_path, frames)
    svc.source.hooks.update({20 + frames_for(20): lambda: svc.mute(30), 20 + frames_for(30): svc.unmute})
    assert svc.run(max_frames=len(frames)) == 0
    assert client.photos == [ALERT, ALERT, (OWNER, "🚶 Person still in view · 1 min")]
    assert client.photo_silent == [False, False, True]
    assert client.media_edits == [(OWNER, 503, LEFT)]


def test_a_status_update_during_an_unmute_leaves_the_paused_message_alone(tmp_path):
    # In view for 140 s, muted at 70 s. /unmute arrives (bot thread) just as the 2-minute status update is
    # due, and is still writing state.json while the camera thread handles that update. The update must not
    # edit the paused message back to "still in view": the unmute starts a new status message instead.
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames)
    svc.source.hooks[AFTER_STATUS] = lambda: svc.mute(30)
    saving, saved, bot = threading.Event(), threading.Event(), []
    save, on_frame, tick = svc._save_mute, svc.engine.on_frame, svc._tick_still_alive

    def slow_save(change):  # /unmute's state write waits until the camera thread has handled its frame
        if bot and threading.current_thread() is bot[0]:
            saving.set()
            saved.wait(5)
        save(change)

    def unmute_as_a_status_update_is_due(now, motion, busy=False):
        actions = on_frame(now, motion, busy)
        if not bot and svc._muted() and any(isinstance(a, StatusUpdate) for a in actions):
            bot.append(threading.Thread(target=svc.unmute))
            bot[0].start()
            assert saving.wait(5)  # the mute is cleared; state.json is being written
        return actions

    def tick_then_let_the_unmute_finish(now):  # the last step of a frame
        tick(now)
        if bot and not saved.is_set():
            saved.set()
            bot[0].join(5)

    svc._save_mute, svc._tick_still_alive = slow_save, tick_then_let_the_unmute_finish
    svc.engine.on_frame = unmute_as_a_status_update_is_due
    assert svc.run(max_frames=len(frames)) == 0

    assert bot and not bot[0].is_alive()
    first, second = [501 + i for i, silent in enumerate(client.photo_silent) if silent]
    assert client.media_edits == [(OWNER, first, MUTED_CAPTION), (OWNER, second, LEFT)]
    assert loud_photos(client) == [ALERT, ALERT]


def with_two_squares():
    """Two people: the square, and a second one to its right."""
    f = with_square()
    f[100:260, 420:580] = 255
    return f


class TwoPeopleDetector(FakeDetector):
    def detect(self, frame):
        found = super().detect(frame)
        if frame[180, 500, 0] == 255:
            found.append(Detection(420, 100, 580, 260, 0.9))
        return found


def test_the_unmute_alert_counts_for_the_cooldown(tmp_path):
    # Muted at 70 s, unmuted at 80 s (a fresh alert), and a second person comes in at 85 s: no new alert
    # within a minute of the fresh one.
    frames = ([blank() for _ in range(20)] + [with_square() for _ in range(frames_for(85))]
              + [with_two_squares() for _ in range(frames_for(10))] + [blank() for _ in range(frames_for(35))])
    svc, client = settled_service(tmp_path, frames, detector=TwoPeopleDetector())
    svc.source.hooks.update({AFTER_STATUS: lambda: svc.mute(30), UNMUTE_AT: svc.unmute})
    assert svc.run(max_frames=len(frames)) == 0
    assert loud_photos(client) == [ALERT, ALERT]
    assert svc.status().alerts_since_start == 2


def test_the_piece_with_the_fresh_alert_is_sent(tmp_path):
    # The person sits still, so later pieces aren't sent; but the piece in which the unmute sent a fresh
    # alert goes out, like the piece of every alert.
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames)
    svc.source.hooks.update({AFTER_STATUS: lambda: svc.mute(30), UNMUTE_AT: svc.unmute})
    assert svc.run(max_frames=len(frames)) == 0
    assert len(client.videos) == 2  # the first piece, and the second (the fresh alert's); not the third
    assert client.videos[1][1].with_suffix(".jpg").exists()  # its snapshot is the fresh alert's


def assert_stopped_first(client, stopped_text=STOPPED):
    """The "stopped" message tells about the stay, and goes out before the photo's final edit and the summary.
    Those say CCTV stopped while the person was in view, never that the person left."""
    stopped = next(text for text in texts(client) if text.startswith(stopped_text))
    assert stopped == stopped_text + "\n" + STAY_LINE
    summary = silent_texts(client)
    assert len(summary) == 1 and summary[0].startswith(STOPPED_SUMMARY_START)
    assert texts(client).index(stopped) < texts(client).index(summary[0])
    assert client.log.index(stopped) < client.log.index(STOPPED_EDIT)
    assert not [text for text in client.log if "left" in text]


def test_stop_during_a_stay_says_so_first(tmp_path):
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames, client=LogClient())
    svc.source.hooks[AFTER_STATUS] = svc.request_stop
    assert svc.run(max_frames=len(frames)) == 0
    assert_stopped_first(client)
    assert svc._stay is None


def test_fast_stop_during_a_stay_says_stopped_first(tmp_path):
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames, client=LogClient())
    asked = []
    svc.source.hooks[AFTER_STATUS] = lambda: (asked.append(time.monotonic()), svc.request_stop(fast=True))
    stop = svc.recorder.stop  # closing the last piece takes a while (the MP4 index rewrite): the final edit
    svc.recorder.stop = lambda: (asked and time.sleep(0.5), stop())[1]  # and summary don't wait for it
    assert svc.run(max_frames=len(frames)) == 0
    assert time.monotonic() - asked[0] < 2.5  # the app is being closed
    assert_stopped_first(client)
    assert svc._stay is None


def test_stop_during_a_stay_offline_keeps_the_line_as_news(tmp_path):
    svc, _ = person_service(tmp_path, [], client=FakeClient(fail=True))
    offline_source(svc, stay_frames(30, after_s=0))  # the frames end while the person is in view
    assert svc.run(max_frames=50) == 0
    assert state_of(tmp_path).news == [UNDELIVERED_STOP, STAY_LINE]

    svc, client = person_service(tmp_path, [blank() for _ in range(5)], keep_state=True)
    assert svc.run(max_frames=5) == 0
    assert texts(client)[0] == "📷 SentryZero online · Armed\n" + UNDELIVERED_STOP + "\n" + STAY_LINE
    assert state_of(tmp_path).news == []


def test_disarm_during_a_stay_still_ends_its_status_photo(tmp_path):
    # /disarm ends the stay: the status photo must not go on saying "still in view".
    frames = stay_frames(frames_for(140))
    svc, client = settled_service(tmp_path, frames)
    svc.source.hooks[AFTER_STATUS] = svc.disarm
    assert svc.run(max_frames=len(frames)) == 0

    status_id = 501 + client.photo_silent.index(True)
    assert client.media_edits == [(OWNER, status_id, STOPPED_EDIT)]  # the person didn't leave: CCTV stopped
    assert [text.startswith(STOPPED_SUMMARY_START) for text in silent_texts(client)] == [True]
    assert loud_photos(client) == [ALERT]
    assert texts(client)[-1] == STOPPED  # the stay was over before CCTV stopped


def test_a_camera_error_during_a_stay_says_stopped(tmp_path):
    frames = stay_frames(frames_for(70), after_s=0)  # the camera fails while the person is in view
    svc, client = settled_service(tmp_path, frames, client=LogClient())
    assert svc.run() == 1
    assert_stopped_first(client, "⚠️ Camera error: no frames. Stopped · not watching.")


def test_a_stopped_stay_counts_its_minutes_to_the_stop(tmp_path):
    # In view for 70 s (last found at 14:33, about 70 s in: 1 min), then stopped 25 s later (about 95 s in:
    # 2 min). The final edit, the summary and the stop line all count to the stop.
    frames = stay_frames(frames_for(70))
    svc, client = settled_service(tmp_path, frames, moving_unix=True, client=LogClient())
    svc.source.hooks[20 + frames_for(95)] = svc.request_stop
    assert svc.run(max_frames=len(frames)) == 0
    assert texts(client)[-2:] == [STOPPED + "\nA person was in view from 14:32 (2 min, on the device).",
                                  "🚶 Person in view · 14:32–14:33 (2 min), until watching stopped\n"
                                  "Recorded: 14:32 14:32\n/get 14:32 sends one"]
    status_id = 501 + client.photo_silent.index(True)
    assert client.media_edits == [(OWNER, status_id, "📴 Stopped 14:33 · person in view 2 min")]


# -- storage work at a stay's start (final review) ------------------------------------------------

TINY_REC = dict(trigger="person", bitrate_kbps=1)  # a piece is about 10 kB


class SequenceClient(FakeClient):
    """Also keeps every text and photo sent in one list, in order: ("text" | "photo", text or caption)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.sequence = []

    def send_message(self, chat_id, text, silent=False):
        result = super().send_message(chat_id, text, silent)
        self.sequence.append(("text", text))
        return result

    def send_photo(self, chat_id, jpeg, caption="", silent=False):
        result = super().send_photo(chat_id, jpeg, caption, silent)
        self.sequence.append(("photo", caption))
        return result


def fill_clips(tmp_path, size, name="20261101-120000.mp4"):
    folder = tmp_path / "clips"
    folder.mkdir(exist_ok=True)
    (folder / name).write_bytes(b"x" * size)
    return folder / name


def test_a_stay_start_sends_the_alert_before_a_storage_message(tmp_path):
    # Storage crosses 80% just before the person appears (0% at ON): the stay's start finds it. The alert
    # photo is queued first; the storage message follows it.
    frames = stay_frames(30)
    svc, client = make_service(tmp_path, [], client=SequenceClient(),
                               recording=dict(TINY_REC, storage_limit_gb=0.001))  # a 1 MB limit
    svc.source = HookSource(frames, at=10, hook=lambda: fill_clips(tmp_path, 850_000))
    assert svc.run(max_frames=len(frames)) == 0
    sent = [(kind, text) for kind, text in client.sequence if kind == "photo" or text.startswith("💾")]
    assert [kind for kind, _ in sent] == ["photo", "text"]
    assert sent[0][1] == ALERT[1] and sent[1][1].startswith("💾 Storage 85% full")


def test_making_room_never_deletes_the_recording_in_progress(tmp_path):
    # A limit smaller than one piece: every piece start deletes all it can. The piece being recorded
    # (already started when the storage is checked) stays.
    old = fill_clips(tmp_path, 1000)
    frames = stay_frames(30)
    seen = []
    svc, _ = make_service(tmp_path, [], recording=dict(TINY_REC, storage_limit_gb=0.000005))  # 5 kB
    svc.source = HookSource(frames, at=40, hook=lambda: seen.append(svc.recorder.current_path))  # mid-stay
    assert svc.run(max_frames=len(frames)) == 0
    assert not old.exists()  # the room was made
    assert seen[0] is not None and seen[0].exists()


class NoVideos(FakeClient):
    """Videos don't get through (a slow or failing upload) until `failing` is cleared: they wait in the
    notifier's queue."""

    def __init__(self):
        super().__init__()
        self.failing = True

    def send_video(self, chat_id, path, caption=""):
        if self.failing:
            raise TelegramError("upload failed")
        return super().send_video(chat_id, path, caption)


def test_making_room_never_deletes_a_piece_waiting_to_be_sent(tmp_path):
    # A limit smaller than one piece. At the split the first piece is queued (not sent yet) and the second
    # has just started: the storage check deletes the old clip and keeps both.
    old = fill_clips(tmp_path, 1000)
    frames = stay_frames(frames_for(70))
    svc, client = make_service(tmp_path, [], client=NoVideos(), recording=dict(TINY_REC, storage_limit_gb=0.000005))
    svc.source = HookSource(frames, at=len(frames), hook=lambda: setattr(client, "failing", False))  # a quick stop
    assert svc.run(max_frames=len(frames)) == 0
    assert not old.exists()
    assert [p.name for p in clips(tmp_path)] == ["20261119-143205-1.mp4", "20261119-143205.mp4"]
