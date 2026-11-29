"""Sends Telegram messages in the background so the camera loop never waits on the network.

Messages queue up (oldest dropped when full), go out in order, are retried with growing
delays when the network is down, and are dropped once they're older than max_age_s.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from sentryzero.telegram import MAX_UPLOAD_BYTES, TelegramAuthError, TelegramChatError, TelegramError

log = logging.getLogger(__name__)

HURRY_S = 1.5  # after hurry() (the app is being closed), a stop waits at most this long


class _RenderFailed(Exception):
    pass


@dataclass
class _Item:
    kind: str          # "text", "photo", "video", "status", "stay" or "unpin" (the status an earlier session pinned)
    payload: Any       # message text, JPEG bytes, clip path, (for "status") a render() callable, (for "stay") (key, jpeg), or None
    caption: str
    created: float
    pending: set[int]  # chats that still need this item
    attempts: int = 0
    next_try: float = 0.0
    delivered: bool = False  # reached at least one chat
    on_done: Callable[[bool], None] | None = None
    rendered: str | None = None  # status text for the current delivery attempt
    done: bool = False  # on_done has been claimed (it fires exactly once)
    silent: bool = False  # a text sent without a notification sound


class Notifier:
    def __init__(self, client, chats: Callable[[], Iterable[int]], max_queue: int = 50,
                 max_age_s: float = 3600.0, retry_delays_s: tuple[float, ...] = (5, 15, 60),
                 clock: Callable[[], float] = time.monotonic,
                 on_sent: Callable[[Path], None] | None = None, board=None, stay_board=None):
        self._client = client
        self._board = board  # pinned-status board: update(chat_id, text), unpin_old(chat_id)
        self._stay_board = stay_board  # stay photo board: update(chat_id, key, jpeg, caption)
        self.dropped = 0  # messages (not status, stay or unpin items) dropped (too old / queue full) with chats pending
        self._chats = chats
        self._on_sent = on_sent  # told about each clip that reached every chat (marks it "sent")
        self.max_age_s = max_age_s
        self.retry_delays_s = retry_delays_s
        self._clock = clock
        self._queue: collections.deque[_Item] = collections.deque(maxlen=max_queue)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._in_flight: set[int] = set()  # id() of items being sent right now, by any thread
        self._flusher: threading.Thread | None = None
        self._join_deadline = 0.0
        self._stop_deadline: float | None = None  # set once stopping has begun
        self._hurry_at: float | None = None

    # -- enqueue (never blocks) -------------------------------------------------------------
    def text(self, msg: str, on_done: Callable[[bool], None] | None = None, silent: bool = False) -> None:
        self._put("text", msg, "", on_done, silent)

    def stay(self, key: int, jpeg: bytes, caption: str) -> None:
        """Queue a stay photo (silent). Only the newest queued one per key is kept."""
        if self._stay_board is None:
            return
        now = self._clock()
        item = _Item("stay", (key, jpeg), caption, created=now, pending=set(self._chats()), next_try=now)
        with self._lock:
            for old in [i for i in self._queue
                        if i.kind == "stay" and i.payload[0] == key and id(i) not in self._in_flight]:
                self._queue.remove(old)
                old.done = True
            finished = self._append(item)
        self._fire(finished)

    def status(self, render: Callable[[], str]) -> None:
        """Queue the pinned status. render() runs at send time; only the newest status is kept."""
        if self._board is None:
            return
        now = self._clock()
        item = _Item("status", render, "", created=now, pending=set(self._chats()), next_try=now)
        with self._lock:
            for old in [i for i in self._queue if i.kind == "status" and id(i) not in self._in_flight]:
                self._queue.remove(old)
                old.done = True
            finished = self._append(item)
        self._fire(finished)

    def unpin_old_status(self) -> None:
        """Queue unpinning the status an earlier session left pinned (STILL-ALIVE MSG is OFF). The board
        never raises here, so it is tried once per chat and never holds up what comes after it."""
        if self._board is not None:
            self._put("unpin", None, "")

    def photo(self, jpeg: bytes, caption: str) -> None:
        self._put("photo", jpeg, caption)

    def video(self, path: Path, caption: str) -> None:
        self._put("video", Path(path), caption)

    def _put(self, kind: str, payload: Any, caption: str,
             on_done: Callable[[bool], None] | None = None, silent: bool = False) -> None:
        now = self._clock()
        item = _Item(kind, payload, caption, created=now, pending=set(self._chats()), next_try=now,
                     on_done=on_done, silent=silent)
        with self._lock:
            finished = self._append(item)
        self._fire(finished)

    def _append(self, item: _Item) -> list[tuple[_Item, bool]]:
        """Queue an item (lock held). Returns the items it pushed out, to be passed to _fire()."""
        finished = []
        if len(self._queue) == self._queue.maxlen:
            log.warning("Notification queue full; dropping the oldest message")
            old = self._queue.popleft()
            self._count_dropped(old)
            if self._claim(old):
                finished.append((old, old.delivered))
        self._queue.append(item)
        return finished

    def _count_dropped(self, item: _Item) -> None:
        if item.pending and item.kind not in ("status", "stay", "unpin"):
            self.dropped += 1

    def _claim(self, item: _Item) -> bool:
        """Lock held. True the first time it's called for an item: its on_done may fire."""
        if item.done:
            return False
        item.done = True
        return True

    def _fire(self, finished: list[tuple[_Item, bool]]) -> None:
        """Call on_done for finished items. Outside the lock; an exception is only logged."""
        for item, ok in finished:
            if item.on_done is None:
                continue
            try:
                item.on_done(ok)
            except Exception:
                log.exception("Delivery callback failed")

    def _finish(self, item: _Item, ok: bool) -> None:
        with self._lock:
            claimed = self._claim(item)
        if claimed:
            self._fire([(item, ok)])

    # -- sending ----------------------------------------------------------------------------
    def drain_once(self, force: bool = False, small_first: bool = False) -> bool:
        """Try the oldest ready item once. Returns True if something was delivered.

        An item another thread is sending right now is skipped. small_first: texts and photos
        before clips (used when time is short).
        """
        now = self._clock()
        finished: list[tuple[_Item, bool]] = []
        with self._lock:
            while self._queue and (now - self._queue[0].created > self.max_age_s or not self._queue[0].pending):
                stale = self._queue.popleft()
                if stale.pending:
                    log.warning("Dropping a %s message older than %.0f s", stale.kind, self.max_age_s)
                self._count_dropped(stale)
                if self._claim(stale):
                    finished.append((stale, stale.delivered))
            waiting = []
            earlier_busy = False  # an older text, photo or status is being sent right now
            for i in self._queue:
                if id(i) in self._in_flight:
                    earlier_busy = earlier_busy or i.kind != "video"
                elif not (i.kind in ("status", "stay") and earlier_busy):
                    waiting.append(i)  # a status or stay photo never overtakes an older message still going out
            if small_first:
                waiting.sort(key=lambda i: i.kind == "video")   # stable: otherwise oldest first
            item = waiting[0] if waiting else None
            if item is not None and not force and item.next_try > now:
                item = None
            if item is not None:
                self._in_flight.add(id(item))
        self._fire(finished)
        if item is None:
            return False
        try:
            return self._deliver(item, now)
        finally:
            with self._lock:
                self._in_flight.discard(id(item))

    def _deliver(self, item: _Item, now: float) -> bool:
        delivered = False
        item.rendered = None
        for chat_id in sorted(item.pending):
            try:
                self._send(item, chat_id)
            except _RenderFailed:
                self._remove(item)
                self._finish(item, item.delivered)
                return delivered
            except TelegramAuthError:
                log.error("Telegram rejected the bot token; dropping the message")
                self._remove(item)
                self._finish(item, item.delivered)
                return delivered
            except TelegramChatError as exc:
                # This chat can't receive anything (blocked the bot, left the group...).
                # Skip it so it never holds up alerts for everyone else.
                log.error("Chat %s can't receive messages, skipping it: %s", chat_id, exc)
                item.pending.discard(chat_id)
                continue
            except TelegramError as exc:
                log.warning("Couldn't send to chat %s (will retry): %s", chat_id, exc)
                continue
            except OSError as exc:
                if item.kind == "video":  # the clip file is gone (deleted, card removed)
                    log.warning("Clip %s is no longer available, skipping it: %s", item.payload, exc)
                    item.pending.clear()
                    break
                log.exception("Couldn't send to chat %s (will retry)", chat_id)
                continue
            except Exception:
                log.exception("Unexpected error sending to chat %s (will retry)", chat_id)
                continue
            item.pending.discard(chat_id)
            item.delivered = delivered = True

        if not item.pending:
            self._remove(item)
            self._finish(item, item.delivered)
            if item.kind == "video" and item.delivered and self._on_sent is not None:
                try:
                    self._on_sent(item.payload)
                except Exception:
                    log.exception("Couldn't mark %s as sent", item.payload)
        else:
            item.attempts += 1
            delay = self.retry_delays_s[min(item.attempts - 1, len(self.retry_delays_s) - 1)]
            item.next_try = now + delay
        return delivered

    def _send(self, item: _Item, chat_id: int) -> None:
        if item.kind == "status":
            if item.rendered is None:  # once per delivery attempt, not per chat
                try:
                    item.rendered = str(item.payload())
                except Exception:
                    log.exception("Couldn't render the status; dropping it")
                    raise _RenderFailed() from None
            self._board.update(chat_id, item.rendered)
        elif item.kind == "unpin":
            self._board.unpin_old(chat_id)
        elif item.kind == "stay":
            self._stay_board.update(chat_id, item.payload[0], item.payload[1], item.caption)
        elif item.kind == "text":
            if item.silent:
                self._client.send_message(chat_id, item.payload, silent=True)
            else:
                self._client.send_message(chat_id, item.payload)
        elif item.kind == "photo":
            self._client.send_photo(chat_id, item.payload, caption=item.caption)
        else:
            size = item.payload.stat().st_size
            if size > MAX_UPLOAD_BYTES:
                self._client.send_message(chat_id, (
                    f"Clip too large for Telegram ({size / (1024 * 1024):.1f} MB), "
                    f"saved on the device: {item.payload.name}"))
            else:
                self._client.send_video(chat_id, item.payload, caption=item.caption)

    def queued_paths(self) -> set[Path]:
        """Clips still waiting to be sent (storage cleanup must not delete these)."""
        with self._lock:
            return {item.payload for item in self._queue if item.kind == "video"}

    def _remove(self, item: _Item) -> None:
        with self._lock:
            for i, queued in enumerate(self._queue):
                if queued is item:
                    del self._queue[i]
                    return

    # -- background thread ------------------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        self._stop_deadline = None
        self._hurry_at = None
        self._thread = threading.Thread(target=self._run, name="notifier", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.drain_once():
                    self._stop.wait(0.2)
            except Exception:  # never let the sender thread die
                log.exception("Notifier error")
                self._stop.wait(1.0)

    def stop(self, flush_timeout_s: float = 5.0, join_timeout_s: float = 10.0) -> None:
        """Stop the thread and send what's still queued, taking at most about
        join_timeout_s + flush_timeout_s (much less after hurry()).

        The flush starts at once, beside an upload that's still running, and sends texts and photos
        before clips: they're quick, and "stopped" matters most. An upload still running at the end
        finishes on its own (the threads are daemons, so they never keep the app alive), and the
        flush leaves it alone: nothing goes out twice.
        """
        self.begin_stop(flush_timeout_s, join_timeout_s)
        self.wait_stopped()

    def begin_stop(self, flush_timeout_s: float = 5.0, join_timeout_s: float = 10.0) -> None:
        """The first half of stop(): returns at once. Calling it again does nothing."""
        if self._stop_deadline is not None:
            return
        now = time.monotonic()
        self._stop.set()
        self._join_deadline = now + join_timeout_s
        self._stop_deadline = now + join_timeout_s + max(0.0, flush_timeout_s)
        if flush_timeout_s > 0:
            # In its own thread, so one slow upload can't hold the caller past the deadline.
            self._flusher = threading.Thread(target=self._flush, name="notifier-flush", daemon=True)
            self._flusher.start()

    def wait_stopped(self) -> None:
        """The second half of stop(): wait for the sender thread, then the flush, until the deadlines."""
        if self._stop_deadline is None:
            return
        for thread, deadline in ((self._thread, self._join_deadline), (self._flusher, self._stop_deadline)):
            while thread is not None and thread.is_alive():
                left = self._hurried(deadline) - time.monotonic()
                if left <= 0:
                    break
                thread.join(min(0.05, left))
        self._thread = self._flusher = None

    def hurry(self) -> None:
        """The app is being closed (the launcher sent SIGTERM): a stop gives up within HURRY_S.

        It only sets a value, so it's safe to call from a signal handler or another thread.
        """
        if self._hurry_at is None:
            self._hurry_at = time.monotonic()

    def _hurried(self, deadline: float) -> float:
        hurry_at = self._hurry_at
        return deadline if hurry_at is None else min(deadline, hurry_at + HURRY_S)

    def _flush(self) -> None:
        while time.monotonic() < self._hurried(self._stop_deadline or 0.0):
            with self._lock:
                if all(id(i) in self._in_flight for i in self._queue):
                    return
            try:
                sent = self.drain_once(force=True, small_first=True)
            except Exception:
                log.exception("Notifier error while flushing")
                sent = False
            if not sent:
                time.sleep(0.1)
