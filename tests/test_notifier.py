import threading
from sentryzero.notifier import Notifier
from sentryzero.telegram import MAX_UPLOAD_BYTES, TelegramAuthError, TelegramError


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FakeClient:
    def __init__(self):
        self.sent = []
        self.failures = {}  # chat_id -> list of exceptions to raise, one per attempt

    def _maybe_fail(self, chat_id):
        queue = self.failures.get(chat_id)
        if queue:
            raise queue.pop(0)

    def send_message(self, chat_id, text):
        self._maybe_fail(chat_id)
        self.sent.append(("text", chat_id, text))

    def send_photo(self, chat_id, jpeg, caption=""):
        self._maybe_fail(chat_id)
        self.sent.append(("photo", chat_id, caption))

    def send_video(self, chat_id, path, caption=""):
        self._maybe_fail(chat_id)
        self.sent.append(("video", chat_id, caption))


def make(chats=(1,), **kw):
    client, clock = FakeClient(), Clock()
    return Notifier(client, lambda: list(chats), clock=clock, **kw), client, clock


def test_text_goes_to_every_chat():
    n, client, _ = make(chats=(1, 2))
    n.text("hello")
    assert n.drain_once() is True
    assert client.sent == [("text", 1, "hello"), ("text", 2, "hello")]


def test_notifier_retries_after_failure():
    n, client, clock = make()
    client.failures[1] = [TelegramError("offline")]
    n.photo(b"jpg", "🚶 Person detected · 14:32:05")
    assert n.drain_once() is False
    clock.t = 4.0
    assert n.drain_once() is False and client.sent == []
    clock.t = 5.0
    assert n.drain_once() is True
    assert client.sent == [("photo", 1, "🚶 Person detected · 14:32:05")]


def test_notifier_drops_stale():
    n, client, clock = make()
    n.text("old news")
    clock.t = 3601.0
    assert n.drain_once() is False and client.sent == []


def test_queue_is_bounded():
    n, client, _ = make()
    for i in range(60):
        n.text(f"m{i}")
    while n.drain_once():
        pass
    assert [s[2] for s in client.sent] == [f"m{i}" for i in range(10, 60)]


def test_big_video_becomes_text(tmp_path):
    big = tmp_path / "20261119-143205.mp4"
    with open(big, "wb") as f:
        f.truncate(MAX_UPLOAD_BYTES + 1)
    n, client, _ = make()
    n.video(big, "🎞 Clip · 14:32:05 · 60s")
    n.drain_once()
    assert client.sent == [("text", 1,
                            "Clip too large for Telegram (50.0 MB), saved on the device: 20261119-143205.mp4")]


def test_only_failed_chat_is_retried():
    n, client, clock = make(chats=(1, 2))
    client.failures[2] = [TelegramError("blip")]
    n.text("hi")
    n.drain_once()
    clock.t = 5.0
    n.drain_once()
    assert client.sent == [("text", 1, "hi"), ("text", 2, "hi")]


def test_auth_error_drops_item():
    n, client, clock = make()
    client.failures[1] = [TelegramAuthError("revoked")]
    n.text("a")
    n.text("b")
    n.drain_once()
    clock.t = 100.0
    while n.drain_once():
        pass
    assert client.sent == [("text", 1, "b")]


def test_stop_flushes_queue():
    n, client, _ = make()
    n.start()
    n.text("bye")
    n.stop(flush_timeout_s=2.0)
    assert ("text", 1, "bye") in client.sent


def test_unreachable_chat_does_not_block_others():
    from sentryzero.telegram import TelegramChatError

    n, client, _ = make(chats=(1, 2))
    client.failures[2] = [TelegramChatError("Forbidden: bot was blocked by the user")] * 10
    n.text("a")
    n.text("b")
    n.drain_once()
    n.drain_once()
    assert client.sent == [("text", 1, "a"), ("text", 1, "b")]


def test_missing_clip_is_skipped_not_stalling(tmp_path):
    clip = tmp_path / "20261119-143205.mp4"
    clip.write_bytes(b"x")
    n, client, _ = make()
    n.video(clip, "🎞 Clip")
    n.photo(b"jpg", "🚶 Person detected")
    clip.unlink()
    n.drain_once()
    n.drain_once()
    assert client.sent == [("photo", 1, "🚶 Person detected")]


def test_unexpected_error_backs_off_instead_of_escaping():
    n, client, clock = make()
    client.failures[1] = [RuntimeError("boom")]
    n.text("a")
    assert n.drain_once() is False
    clock.t = 5.0
    assert n.drain_once() is True and client.sent == [("text", 1, "a")]


def test_queued_paths_lists_pending_clips(tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    n, _, _ = make()
    n.video(clip, "c")
    n.text("t")
    assert n.queued_paths() == {clip}


def test_on_sent_is_called_after_a_video_reaches_every_chat(tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    done = []
    n, client, clock = make(chats=(1, 2), on_sent=done.append)
    client.failures[2] = [TelegramError("offline")]
    n.video(clip, "clip")
    n.drain_once()
    assert done == []                  # chat 2 still waiting
    clock.t += 100
    n.drain_once()
    assert done == [clip]
    n.text("hello")
    n.drain_once()
    assert done == [clip]


def test_stop_does_not_wait_for_a_slow_upload_but_still_sends_the_text(tmp_path):
    import threading
    import time
    from pathlib import Path

    uploading = threading.Event()

    class Slow(FakeClient):
        def send_video(self, chat_id, path, caption=""):
            self.sent.append(("video", chat_id, caption))
            uploading.set()
            time.sleep(5)

    a, b = Path(tmp_path) / "a.mp4", Path(tmp_path) / "b.mp4"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    client = Slow()
    n = Notifier(client, lambda: [1])
    n.video(a, "a")
    n.start()
    assert uploading.wait(2)          # clip a is uploading (slowly) in the sender thread
    n.video(b, "b")
    n.text("stopped")
    started = time.monotonic()
    n.stop(flush_timeout_s=1.0, join_timeout_s=0.5)
    assert time.monotonic() - started < 1.8
    # the text goes first; clip a is left to its upload, never started twice; clip b is tried
    assert client.sent == [("video", 1, "a"), ("text", 1, "stopped"), ("video", 1, "b")]


# -- final review fixes ------------------------------------------------------------------------

def _slow_upload_notifier(tmp_path, upload_s):
    import threading
    import time
    from pathlib import Path

    uploading, sent_at = threading.Event(), {}

    class Slow(FakeClient):
        def send_video(self, chat_id, path, caption=""):
            uploading.set()
            time.sleep(upload_s)

        def send_message(self, chat_id, text):
            sent_at[text] = time.monotonic()
            super().send_message(chat_id, text)

    a, b = Path(tmp_path) / "a.mp4", Path(tmp_path) / "b.mp4"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    n = Notifier(Slow(), lambda: [1])
    n.video(a, "a")
    n.start()
    assert uploading.wait(2)          # clip a is uploading (slowly) in the sender thread
    n.video(b, "b")
    return n, sent_at


def test_a_normal_stop_sends_texts_at_once_beside_a_slow_upload(tmp_path):
    import threading
    import time

    n, sent_at = _slow_upload_notifier(tmp_path, upload_s=3)
    n.text("stopped")
    started = time.monotonic()
    stopper = threading.Thread(target=n.stop, kwargs={"flush_timeout_s": 5.0, "join_timeout_s": 10.0})
    stopper.start()
    time.sleep(1.0)
    assert "stopped" in sent_at and sent_at["stopped"] - started < 0.5   # not after the 3 s upload
    getattr(n, "hurry", lambda: None)()
    stopper.join(5)


def test_hurry_cuts_a_normal_stop_short(tmp_path):
    import threading
    import time

    from sentryzero.notifier import HURRY_S

    n, _ = _slow_upload_notifier(tmp_path, upload_s=5)
    started = time.monotonic()
    threading.Timer(0.3, lambda: n.hurry()).start()     # the launcher sends SIGTERM
    n.stop(flush_timeout_s=30.0, join_timeout_s=10.0)
    assert time.monotonic() - started < 0.3 + HURRY_S + 0.3


class FakeBoard:
    def __init__(self):
        self.calls = []
        self.failures = []

    def update(self, chat_id, text):
        if self.failures:
            raise self.failures.pop(0)
        self.calls.append((chat_id, text))


def make_with_board(chats=(1,), **kw):
    board = FakeBoard()
    n, client, clock = make(chats=chats, board=board, **kw)
    return n, board, clock


def test_on_done_true_after_delivery():
    n, _, _ = make()
    got = []
    n.text("x", on_done=got.append)
    n.drain_once()
    assert got == [True]


def test_on_done_false_and_dropped_when_too_old():
    n, client, clock = make()
    got = []
    client.failures[1] = [TelegramError("offline")]
    n.text("x", on_done=got.append)
    n.drain_once()
    clock.t += 3601
    n.drain_once()
    assert got == [False] and n.dropped == 1


def test_dropped_counts_overflow():
    n, _, _ = make(max_queue=2)
    got = []
    n.text("a", on_done=got.append)
    n.text("b")
    n.text("c")
    assert n.dropped == 1 and got == [False]


def test_on_done_false_on_auth_error_and_chat_refused():
    n, client, _ = make(chats=(1, 2))
    got = []
    client.failures[1] = [TelegramAuthError("bad")]
    n.text("x", on_done=got.append)
    n.drain_once()
    assert got == [False] and n.dropped == 0
    from sentryzero.telegram import TelegramChatError
    n2, client2, _ = make()
    got2 = []
    client2.failures[1] = [TelegramChatError("blocked")]
    n2.text("x", on_done=got2.append)
    n2.drain_once()
    assert got2 == [False]


def test_on_done_exception_is_swallowed():
    n, _, _ = make()
    def boom(ok):
        raise RuntimeError("x")
    n.text("x", on_done=boom)
    assert n.drain_once() is True


def test_status_is_rendered_at_send_time_and_sent_through_the_board():
    n, board, _ = make_with_board()
    state = {"v": 1}
    n.status(lambda: f"v{state['v']}")
    state["v"] = 2
    n.drain_once()
    assert board.calls == [(1, "v2")]


def test_only_the_newest_status_is_kept():
    n, board, _ = make_with_board()
    for i in range(3):
        n.status(lambda i=i: f"s{i}")
    while n.drain_once():
        pass
    assert board.calls == [(1, "s2")]


def test_status_without_board_is_ignored():
    n, _, _ = make()
    n.status(lambda: "x")
    assert n.drain_once() is False


def test_stale_status_is_not_counted_as_dropped():
    n, board, clock = make_with_board()
    board.failures = [TelegramError("offline")]
    n.status(lambda: "x")
    n.drain_once()
    clock.t += 3601
    n.drain_once()
    assert n.dropped == 0 and board.calls == []


def test_status_render_error_drops_item():
    n, board, _ = make_with_board()
    def bad():
        raise ValueError("x")
    n.status(bad)
    n.drain_once()
    assert board.calls == [] and n.drain_once() is False


class _Gate:
    def __init__(self, block):
        self.block = block
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.log = []

    def hit(self, text):
        if text == self.block:
            self.entered.set()
            self.gate.wait(5)
        self.log.append(text)


class _GateClient(_Gate):
    def send_message(self, chat_id, text, **kw):
        self.hit(text)


class _GateBoard(_Gate):
    def update(self, chat_id, text):
        self.hit(text)


def _in_flight_thread(n, gate):
    t = threading.Thread(target=n.drain_once)
    t.start()
    assert gate.entered.wait(2)
    return t


def test_status_waits_for_older_text_in_flight():
    client, board = _GateClient("stopped"), _GateBoard(None)
    n = Notifier(client, lambda: [1], board=board)
    n.text("stopped")
    t = _in_flight_thread(n, client)
    n.status(lambda: "final")
    assert n.drain_once(force=True, small_first=True) is False
    assert board.log == []
    client.gate.set()
    t.join()
    assert n.drain_once(force=True, small_first=True) is True
    assert client.log == ["stopped"] and board.log == ["final"]


def test_status_waits_for_older_status_in_flight():
    board = _GateBoard("old")
    n = Notifier(FakeClient(), lambda: [1], board=board)
    n.status(lambda: "old")
    t = _in_flight_thread(n, board)
    n.status(lambda: "final")
    assert n.drain_once(force=True, small_first=True) is False
    board.gate.set()
    t.join()
    n.drain_once(force=True, small_first=True)
    assert board.log == ["old", "final"]


def test_status_is_not_held_back_by_a_clip_upload(tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")

    class VideoGate(_GateBoard):
        def send_video(self, chat_id, path, caption=""):
            self.hit("video")

    client, board = VideoGate("video"), FakeBoard()
    n = Notifier(client, lambda: [1], board=board)
    n.video(clip, "c")
    t = _in_flight_thread(n, client)
    n.status(lambda: "final")
    assert n.drain_once(force=True, small_first=True) is True
    assert board.calls == [(1, "final")]
    client.gate.set()
    t.join()


def test_on_done_true_when_partly_delivered_then_too_old():
    n, client, clock = make(chats=(1, 2))
    got = []
    client.failures[2] = [TelegramError("offline")] * 5
    n.text("x", on_done=got.append)
    n.drain_once()
    clock.t += 3601
    n.drain_once()
    assert got == [True] and n.dropped == 1


class UnpinBoard(FakeBoard):
    def __init__(self):
        super().__init__()
        self.unpinned = []

    def unpin_old(self, chat_id):
        self.unpinned.append(chat_id)


def test_unpin_old_status_goes_through_the_board_once_per_chat():
    board = UnpinBoard()
    n, client, _ = make(chats=(1, 2), board=board)
    n.unpin_old_status()
    n.photo(b"jpg", "🚶 Person detected")
    assert n.drain_once() is True and board.unpinned == [1, 2]
    assert n.drain_once() is True and [s[0] for s in client.sent] == ["photo", "photo"]
    assert n.drain_once() is False and board.unpinned == [1, 2]    # tried once, never again


def test_unpin_old_status_without_board_is_ignored():
    n, _, _ = make()
    n.unpin_old_status()
    assert n.drain_once() is False


def test_an_unpin_left_too_long_is_not_counted_as_a_dropped_message():
    board = UnpinBoard()
    n, client, clock = make(board=board)
    client.failures[1] = [TelegramError("offline")]
    n.text("online")
    n.unpin_old_status()
    n.drain_once()
    clock.t += 3601
    n.drain_once()
    assert n.dropped == 1                             # the text only


class FakeStayBoard:
    def __init__(self):
        self.updates = []  # (chat_id, key, caption) of the updates that worked
        self.offline = False

    def update(self, chat_id, key, jpeg, caption):
        if self.offline:
            raise TelegramError("offline")
        self.updates.append((chat_id, key, caption))


def make_stay(chats=(1,)):
    board = FakeStayBoard()
    n, client, clock = make(chats=chats, stay_board=board)
    return n, client, clock, board


def test_silent_text_goes_out_silently():
    class SilentClient(FakeClient):
        def send_message(self, chat_id, text, silent=False):
            self.sent.append(("text", chat_id, text, silent))

    client, clock = SilentClient(), Clock()
    n = Notifier(client, lambda: [1], clock=clock)
    n.text("quiet", silent=True)
    n.text("loud")
    while n.drain_once():
        pass
    assert client.sent == [("text", 1, "quiet", True), ("text", 1, "loud", False)]


def test_only_the_newest_stay_photo_waits():
    n, _, clock, board = make_stay()
    board.offline = True
    for i in range(5):
        n.stay(1, b"j", f"cap {i}")
        n.drain_once()  # fails, not in flight afterwards
        clock.t += 1
    board.offline = False
    clock.t += 100
    while n.drain_once():
        pass
    assert board.updates == [(1, 1, "cap 4")]


def test_stay_photos_of_another_key_are_kept():
    n, _, _, board = make_stay()
    n.stay(1, b"j", "one")
    n.stay(2, b"j", "two")
    while n.drain_once():
        pass
    assert board.updates == [(1, 1, "one"), (1, 2, "two")]


def test_stay_items_are_not_counted_as_dropped():
    n, _, clock, board = make_stay()
    n.stay(1, b"j", "old")
    clock.t = 3601.0
    assert n.drain_once() is False
    assert board.updates == [] and n.dropped == 0


def test_stay_without_board_is_ignored():
    n, client, _ = make()
    n.stay(1, b"j", "x")
    assert n.drain_once() is False
