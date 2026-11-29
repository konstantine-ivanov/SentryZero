"""The person-mode engine: decides WHEN a stay starts, how it is cut into pieces, and when to alert.

Pure logic (no camera, files or network; no cv2, numpy, picamera2 or service). A "stay" is the
time a person is in view; it is recorded in pieces of max_clip_s. Time is passed in as seconds
from any steady clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence, Union

from .engine import CheckPerson, EndClip, SendAlert, StartClip
from .movement import moved


@dataclass(frozen=True)
class StatusUpdate:
    """Put a fresh photo in the stay's status message."""
    minutes: int


@dataclass(frozen=True)
class StayEnded:
    """The stay is over (comes right after its last EndClip)."""


Action = Union[StartClip, EndClip, CheckPerson, SendAlert, StatusUpdate, StayEnded]


class PersonEngine:
    def __init__(self, max_clip_s: float, check_interval_s: float, cooldown_s: float,
                 record_when_disarmed: bool = False, armed: bool = True,
                 stay_end_s: float = 30.0, status_every_s: float = 60.0):
        self.max_clip_s = max_clip_s
        self.check_interval_s = check_interval_s
        self.cooldown_s = cooldown_s
        self.record_when_disarmed = record_when_disarmed
        self.stay_end_s = stay_end_s
        self.status_every_s = status_every_s
        self._armed = armed
        self._last_check: float | None = None
        self._last_alert: float | None = None
        self._reset_stay()

    def _reset_stay(self) -> None:
        self._stay = False
        self._stay_start = 0.0
        self._piece_start = 0.0
        self._piece_index = 0
        self._piece_moved = False
        self._last_seen = 0.0
        self._highest = 0
        self._alerted = False
        self._boxes: Sequence = []
        self._next_status: float | None = None

    @property
    def armed(self) -> bool:
        return self._armed

    @property
    def recording(self) -> bool:
        return self._stay

    def _active(self) -> bool:
        return self._armed or self.record_when_disarmed

    def set_armed(self, armed: bool, now: float) -> list[Action]:
        self._armed = armed
        if self._stay and not self._active():
            return self._end_stay()
        return []

    def finish(self) -> list[Action]:
        return self._end_stay() if self._stay else []

    def note_alert(self, now: float) -> None:
        """The service sent an alert of its own (a fresh one after /unmute). It counts as the stay's alert and
        starts the cooldown, as one from _maybe_alert does, and the piece in progress is sent when it ends.
        Does nothing without a stay."""
        if self._stay:
            self._last_alert = now
            self._alerted = True
            self._piece_moved = True

    def on_frame(self, now: float, motion: bool, detector_busy: bool = False) -> list[Action]:
        if not self._active():
            return []
        actions: list[Action] = []
        if self._stay:
            if now - self._last_seen >= self.stay_end_s:
                return self._end_stay()
            status_due = self._next_status is not None and now >= self._next_status
            if now - self._piece_start >= self.max_clip_s:
                actions.append(EndClip(self._send()))
                actions.append(StartClip())
                first_split = self._piece_index == 0
                self._piece_index += 1
                self._piece_start = now
                self._piece_moved = False
                if first_split or status_due:
                    self._next_status = now + self.status_every_s
                    if self._armed:
                        actions.append(self._status(now))
            elif status_due:
                self._next_status = now + self.status_every_s
                if self._armed:
                    actions.append(self._status(now))
            want_check = True
        else:
            want_check = motion
        if (want_check and not detector_busy
                and (self._last_check is None or now - self._last_check >= self.check_interval_s)):
            self._last_check = now
            actions.append(CheckPerson())
        return actions

    def on_person(self, now: float, detections: Sequence) -> list[Action]:
        if not self._active() or not detections:
            return []
        count = len(detections)
        if not self._stay:
            self._stay = True
            self._stay_start = now
            self._piece_start = now
            self._piece_index = 0
            self._piece_moved = False
            self._last_seen = now
            self._highest = count
            self._boxes = list(detections)
            self._next_status = None
            return [StartClip()] + self._maybe_alert(now)
        self._last_seen = now
        actions: list[Action] = []
        if count > self._highest:
            self._highest = count
            self._piece_moved = True
            actions = self._maybe_alert(now)
        elif count > len(self._boxes):
            pass  # a person re-found after a miss: not movement
        elif moved(self._boxes, detections):
            self._piece_moved = True
        self._boxes = list(detections)
        if not actions and not self._alerted:
            actions = self._maybe_alert(now)
        return actions

    def _maybe_alert(self, now: float) -> list[Action]:
        if self._armed and (self._last_alert is None or now - self._last_alert >= self.cooldown_s):
            self._last_alert = now
            self._alerted = True
            self._piece_moved = True
            return [SendAlert()]
        return []

    def _send(self) -> bool:
        return True if self._piece_index == 0 else self._piece_moved

    def _status(self, now: float) -> StatusUpdate:
        return StatusUpdate(max(0, round((now - self._stay_start) / 60)))

    def _end_stay(self) -> list[Action]:
        send = self._send()
        self._reset_stay()
        return [EndClip(send), StayEnded()]
