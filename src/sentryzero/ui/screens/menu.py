"""The first screen: Test camera, Start watch, Setup, Recorded, Help.

A short ESC never closes the app: it shows "HOLD ESC 3 S TO EXIT" for three seconds
(holding ESC makes the launcher stop the app: see app.py). The EXIT soft key closes the app.
"""

from __future__ import annotations

from sentryzero.clips import list_clips
from sentryzero.ui import keys
from sentryzero.ui.screen import EXIT, STAY, Nav, Screen, push
from sentryzero.ui.theme import new_frame
from sentryzero.ui.widgets import ListItem, draw_list, draw_soft_keys, draw_top_bar

ITEMS = (
    ("TEST CAMERA", "Live view, nothing recorded"),
    ("START WATCH", "Records clips, alerts your phone"),
    ("SETUP", "Telegram, sensitivity, screen, storage"),
    ("RECORDED", "Play, send or delete clips"),
    ("HELP", "Keys, Telegram, clips, privacy"),
)

ITEM_ICONS = ("camera", "eye", "sliders", "clip", "help")

HINT_TEXT = "HOLD ESC 3 S TO EXIT"
HINT_S = 3.0

TELEGRAM_LABELS = {"OK": "TG OK", "NOT_SET": "NO TG", "NO_CHAT": "NO CHAT", "REJECTED": "TG ERR",
                   "OFFLINE": "OFFLINE", "CHECKING": "..."}


class MenuScreen(Screen):
    help_topic = "start"
    title = "SENTRYZERO"

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.selected = 0
        self.hint_until = 0.0

    def items(self) -> list[ListItem]:
        health = self.ctx.health.current().state if self.ctx.health else "CHECKING"
        clips = len(list_clips(self.ctx.settings.recording.clips_dir))
        values = ("", TELEGRAM_LABELS.get(health, health), "", str(clips), "")
        return [ListItem(title, value, detail, icon=icon)
                for (title, detail), value, icon in zip(ITEMS, values, ITEM_ICONS)]

    def on_key(self, event) -> Nav:
        k = event.key
        if k in (keys.SOFT1, keys.UP):
            self.selected = (self.selected - 1) % len(ITEMS)
        elif k in (keys.SOFT2, keys.DOWN):
            self.selected = (self.selected + 1) % len(ITEMS)
        elif k in (keys.SOFT3, keys.OK):
            return push(self._open(self.selected))
        elif k == keys.SOFT5:
            return EXIT
        elif k == keys.ESC:
            self.hint_until = self.ctx.clock() + HINT_S
        return STAY

    @staticmethod
    def _open(index: int) -> Screen:
        # Imported here, not at the top: the camera screens pull in OpenCV and picamera2.
        if index == 0:
            from sentryzero.ui.screens.testcam import TestCameraScreen
            return TestCameraScreen()
        if index == 1:
            from sentryzero.ui.screens.cctv import CctvScreen
            return CctvScreen()
        if index == 2:
            from sentryzero.ui.screens.setup import SetupScreen
            return SetupScreen()
        if index == 3:
            from sentryzero.ui.screens.recorded import RecordedScreen
            return RecordedScreen()
        from sentryzero.ui.screens.help import HelpScreen
        return HelpScreen()

    def overlay_text(self) -> str | None:
        return HINT_TEXT if self.ctx.clock() < self.hint_until else None

    def tick(self, now: float) -> bool:
        return True   # once a second: clock, battery, Telegram state

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        draw_list(img, self.items(), self.selected)
        draw_soft_keys(img, ["UP", "DOWN", "OPEN", None, "EXIT"])
        return img
