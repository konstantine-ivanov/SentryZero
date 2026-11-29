"""The event engine: decides WHEN to record, check for a person and alert.

It is pure logic (no camera, no files, no network), so every rule is easy to test.
Time is passed in as seconds from any steady clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union


@dataclass(frozen=True)
class StartClip:
    """Start recording a new clip (the recorder adds the pre-roll)."""


@dataclass(frozen=True)
class EndClip:
    """Finish the current clip. person_seen: a person was confirmed during it."""
    person_seen: bool


@dataclass(frozen=True)
class CheckPerson:
    """Run the person detector on the current frame."""


@dataclass(frozen=True)
class SendAlert:
    """Send a "person detected" notification now."""


Action = Union[StartClip, EndClip, CheckPerson, SendAlert]


class EventEngine:
    def __init__(self, post_roll_s: float, max_clip_s: float, check_interval_s: float, cooldown_s: float,
                 record_when_disarmed: bool = False, armed: bool = True):
        self.post_roll_s = post_roll_s
        self.max_clip_s = max_clip_s
        self.check_interval_s = check_interval_s
        self.cooldown_s = cooldown_s
        self.record_when_disarmed = record_when_disarmed
        self._armed = armed
        self._recording = False
        self._clip_start = 0.0
        self._last_motion = 0.0
        self._person_seen = False
        self._last_check: float | None = None
        self._last_alert: float | None = None

    @property
    def armed(self) -> bool:
        return self._armed

    @property
    def recording(self) -> bool:
        return self._recording

    def _active(self) -> bool:
        return self._armed or self.record_when_disarmed

    def set_armed(self, armed: bool, now: float) -> list[Action]:
        self._armed = armed
        if self._recording and not self._active():
            return [self._end_clip()]
        return []

    def on_frame(self, now: float, motion: bool, detector_busy: bool = False) -> list[Action]:
        if not self._active():
            return []
        actions: list[Action] = []
        if self._recording:
            if motion:
                self._last_motion = now
            if now - self._last_motion >= self.post_roll_s:
                actions.append(self._end_clip())
            elif now - self._clip_start >= self.max_clip_s:
                actions.append(self._end_clip())
                actions.append(self._start_clip(now))
        elif motion:
            actions.append(self._start_clip(now))

        if (self._armed and self._recording and motion and not detector_busy
                and (self._last_check is None or now - self._last_check >= self.check_interval_s)):
            self._last_check = now
            actions.append(CheckPerson())
        return actions

    def finish(self) -> list[Action]:
        """Shutting down: end the clip in progress (so a clip with a person still gets sent)."""
        return [self._end_clip()] if self._recording else []

    def on_person(self, now: float, found: bool) -> list[Action]:
        if not found:
            return []
        if self._recording:
            self._person_seen = True
        if self._armed and (self._last_alert is None or now - self._last_alert >= self.cooldown_s):
            self._last_alert = now
            return [SendAlert()]
        return []

    def _start_clip(self, now: float) -> StartClip:
        self._recording = True
        self._clip_start = now
        self._last_motion = now
        self._person_seen = False
        return StartClip()

    def _end_clip(self) -> EndClip:
        self._recording = False
        return EndClip(self._person_seen)
