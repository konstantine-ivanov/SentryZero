"""HELP: a list of topics, and a scrolling page for the chosen one."""

from __future__ import annotations

from PIL import ImageDraw

from sentryzero.ui import keys, theme
from sentryzero.ui.help_text import TOPICS, topic, wrap
from sentryzero.ui.screen import POP, STAY, Nav, Screen, push
from sentryzero.ui.theme import new_frame
from sentryzero.ui.widgets import ListItem, draw_list, draw_soft_keys, draw_top_bar


class HelpScreen(Screen):
    title = "HELP"
    help_topic = None
    closes_when_idle = True

    def __init__(self):
        self.selected = 0

    def on_key(self, event) -> Nav:
        k = event.key
        if k in (keys.SOFT1, keys.UP):
            self.selected = (self.selected - 1) % len(TOPICS)
        elif k in (keys.SOFT2, keys.DOWN):
            self.selected = (self.selected + 1) % len(TOPICS)
        elif k in (keys.SOFT3, keys.OK):
            return push(HelpPageScreen(TOPICS[self.selected].key))
        elif k in (keys.SOFT5, keys.ESC, keys.HELP):
            return POP
        return STAY

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        draw_list(img, [ListItem(t.title) for t in TOPICS], self.selected)
        draw_soft_keys(img, ["UP", "DOWN", "OPEN", None, "BACK"])
        return img


class HelpPageScreen(Screen):
    help_topic = None
    closes_when_idle = True
    VISIBLE_LINES = 6
    LINE_H = 18

    def __init__(self, key: str):
        t = topic(key)
        self.title = t.title
        self.lines = wrap(t.text)
        self.first = 0

    def _last_first(self) -> int:
        return max(0, len(self.lines) - self.VISIBLE_LINES)

    def soft_enabled(self) -> list[bool]:
        return [self.first > 0, self.first < self._last_first(), False, False, True]

    def on_key(self, event) -> Nav:
        k = event.key
        if k in (keys.SOFT1, keys.UP):
            self.first = max(0, self.first - 1)
        elif k in (keys.SOFT2, keys.DOWN):
            self.first = min(self._last_first(), self.first + 1)
        elif k in (keys.SOFT5, keys.ESC, keys.HELP):
            return POP
        return STAY

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        d = ImageDraw.Draw(img)
        shown = self.lines[self.first:self.first + self.VISIBLE_LINES]
        for i, line in enumerate(shown):
            if line:
                d.text((6, theme.TOP_H + 12 + i * self.LINE_H), line, font=theme.font(theme.TEXT_PX),
                       fill=theme.FG, anchor="lm")
        draw_soft_keys(img, ["UP", "DOWN", None, None, "BACK"], self.soft_enabled())
        return img
