"""What every screen of the app looks like to the app loop.

A screen draws itself (render), reacts to keys (on_key), updates on a timer (tick) and says
where to go next with a Nav: stay, push a new screen on top, pop back, replace itself, or exit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image

from sentryzero.ui.theme import new_frame
from sentryzero.ui.widgets import draw_top_bar

if TYPE_CHECKING:
    from sentryzero.ui.app import AppContext
    from sentryzero.ui.keys import KeyEvent
    from sentryzero.ui.status import TopStatus


@dataclass(frozen=True)
class Nav:
    kind: str                      # "stay", "push", "pop", "replace" or "exit"
    screen: "Screen | None" = None


STAY = Nav("stay")
POP = Nav("pop")
EXIT = Nav("exit")


def push(screen: "Screen") -> Nav:
    return Nav("push", screen)


def replace(screen: "Screen") -> Nav:
    return Nav("replace", screen)


class Screen:
    title = ""
    wants_dark = False        # True: switch the screen off (CCTV after a while)
    tick_interval_s = 1.0     # how often tick() runs while this screen is on top
    help_topic: str | None = None   # the help page fn+H opens; None: the screen gets the key itself
    closes_when_idle = False        # True: the app closes this screen after a minute without a key, if a watching screen is below
    tick_when_covered = False       # True: tick() keeps running (about once a second) under another screen

    def enter(self, ctx: "AppContext") -> None:
        self.ctx = ctx

    def pause(self) -> None:
        """Another screen was put on top of this one."""

    def resume(self) -> None:
        """This screen is on top again."""

    def leave(self) -> None:
        """This screen is closed (popped or replaced): free what it holds."""

    def on_key(self, event: "KeyEvent") -> Nav:
        return STAY

    def tick(self, now: float) -> bool:
        """Periodic update. Return True when the screen needs redrawing."""
        return False

    def overlay_text(self) -> str | None:
        """A short note the app shows in the middle over a darkened screen, or None."""
        return None

    def render(self, status: "TopStatus | None") -> Image.Image:
        img = new_frame()
        draw_top_bar(img, self.title, status)
        return img

    def stop(self, fast: bool) -> None:
        """The app is closing. fast=True: the launcher is about to kill us, finish within ~2 s."""

    def hurry(self) -> None:
        """The launcher sent SIGTERM, maybe while this screen is in the middle of a slow step (CCTV
        finishing a clip): make that step finish fast. Runs inside the signal handler: only set values."""
