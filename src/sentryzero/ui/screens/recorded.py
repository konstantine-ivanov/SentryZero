"""Recorded: the clips on the card. Play one on the screen, send it to Telegram, delete it.

Listing needs no video library (see clips.py). Only the player opens OpenCV, when it starts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PIL import Image

from sentryzero.clips import delete_clip, list_clips
from sentryzero.ui import keys, theme
from sentryzero.ui.screen import POP, STAY, Nav, Screen, push
from sentryzero.ui.sender import app_sender, telegram_ready
from sentryzero.ui.widgets import ListItem, draw_list, draw_soft_keys, draw_text_center, draw_top_bar, fit_picture

DELETE_CONFIRM_S = 3.0


def _detail(info) -> str:
    return " · ".join(["Person seen" if info.person else "No person",
                       "sent to Telegram" if info.sent else "not sent",
                       f"{info.size / 1_000_000:.1f} MB"])


class RecordedScreen(Screen):
    help_topic = "clips"

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.selected = 0
        self.message = ""
        self._del_armed_at: float | None = None
        self._sending: Path | None = None

    @property
    def title(self) -> str:
        return f"RECORDED {len(self._clips())}"

    def _clips(self):
        return list_clips(self.ctx.settings.recording.clips_dir)

    def items(self) -> list[ListItem]:
        items = []
        for i, info in enumerate(self._clips()):
            detail, color = _detail(info), None
            if i == self.selected and self._del_armed_at is not None:
                detail, color = "PRESS DEL AGAIN TO DELETE", theme.ORANGE
            elif i == self.selected and self.message:
                detail = self.message
            items.append(ListItem(info.started.strftime("%d.%m %H:%M"), f"{info.duration_s}S", detail, color))
        return items

    def on_key(self, event) -> Nav:
        clips = self._clips()
        k = event.key
        if k != keys.DEL:
            self._del_armed_at = None
        if k in (keys.SOFT5, keys.ESC):
            return POP
        if not clips:
            return STAY
        self.selected = min(self.selected, len(clips) - 1)
        if k in (keys.SOFT1, keys.UP):
            self.selected = (self.selected - 1) % len(clips)
            self.message = ""
        elif k in (keys.SOFT2, keys.DOWN):
            self.selected = (self.selected + 1) % len(clips)
            self.message = ""
        elif k in (keys.SOFT3, keys.OK):
            return push(PlayerScreen(clips[self.selected].path))
        elif k == keys.SOFT4:
            self._send(clips[self.selected].path)
        elif k == keys.DEL:
            now = self.ctx.clock()
            if self._del_armed_at is not None and now - self._del_armed_at <= DELETE_CONFIRM_S:
                delete_clip(clips[self.selected])
                self._del_armed_at = None
                self.selected = max(0, min(self.selected, len(clips) - 2))
            else:
                self._del_armed_at = now
        return STAY

    def _send(self, path: Path) -> None:
        if not telegram_ready(self.ctx):
            self.message = "TELEGRAM NOT SET UP"
            return
        app_sender(self.ctx).video(path, f"🎞 Clip · {path.stem}")   # keeps going after leaving
        self._sending = path
        self.message = "SENDING..."

    def tick(self, now: float) -> bool:
        if self._sending is not None and self._sending.with_suffix(".sent").exists():
            self.message, self._sending = "SENT", None
        return True

    def render(self, status):
        img = theme.new_frame()
        draw_top_bar(img, self.title, status)
        items = self.items()
        if items:
            draw_list(img, items, min(self.selected, len(items) - 1))
            draw_soft_keys(img, ["UP", "DOWN", "PLAY", "SEND", "BACK"])
        else:
            draw_text_center(img, "NO CLIPS YET", 70, 13, theme.DIM)
            draw_soft_keys(img, [None, None, None, None, "BACK"])
        return img


class PlayerScreen(Screen):
    """Plays one clip on the screen at its own speed (dropping frames when the CPU is behind)."""
    help_topic = "clips"

    def __init__(self, path: Path, open_video: Callable[[str], object] | None = None):
        self.path = Path(path)
        self._open_video = open_video

    @property
    def title(self) -> str:
        return self.path.stem

    def enter(self, ctx) -> None:
        super().enter(ctx)
        import cv2   # only now: the menu must not load OpenCV

        self._cv2 = cv2
        self.video = (self._open_video or cv2.VideoCapture)(str(self.path))
        fps = self.video.get(cv2.CAP_PROP_FPS) or 15.0
        self.fps = fps if 1 <= fps <= 60 else 15.0
        self.tick_interval_s = 1 / self.fps
        self.frame = None
        self.ended = self.paused = False
        self._t0: float | None = None
        self._shown = -1
        self._paused_at = 0.0
        self._paused_by_help = False

    def tick(self, now: float) -> bool:
        if self.ended or self.paused:
            return False
        if self._t0 is None:
            self._t0 = now
        target = int((now - self._t0) * self.fps)
        new = False
        while self._shown < target:
            ok, frame = self.video.read()
            if not ok or frame is None:
                self.ended = True
                return True
            self._shown += 1
            self.frame, new = frame, True
        return new

    def on_key(self, event) -> Nav:
        if event.key in (keys.SOFT5, keys.ESC):
            return POP
        if event.key == keys.SOFT1 and not self.ended:
            self._toggle_pause()
        return STAY

    def _toggle_pause(self) -> None:
        now = self.ctx.clock()
        if self.paused and self._t0 is not None:
            self._t0 += now - self._paused_at      # so no frames are skipped after PLAY
        self._paused_at = now
        self.paused = not self.paused

    def pause(self) -> None:
        """A help page covers the player: stop, and remember that we did it."""
        self._paused_by_help = not self.paused and not self.ended
        if self._paused_by_help:
            self._toggle_pause()

    def resume(self) -> None:
        if self._paused_by_help:
            self._paused_by_help = False
            self._toggle_pause()

    def render(self, status):
        img = theme.new_frame()
        if self.frame is not None:
            h, w = self.frame.shape[:2]
            x, y, pw, ph = fit_picture(w, h)
            small = self._cv2.resize(self.frame, (pw, ph), interpolation=self._cv2.INTER_AREA)
            img.paste(Image.fromarray(small[..., ::-1].copy()), (x, y))       # BGR -> RGB
        draw_top_bar(img, self.title, status)
        if self.ended:
            draw_text_center(img, "END", 76, 14, theme.ORANGE)
        draw_soft_keys(img, [None if self.ended else ("PLAY" if self.paused else "PAUSE"), None, None, None, "BACK"])
        return img

    def leave(self) -> None:
        try:
            self.video.release()
        except Exception:
            pass

    def stop(self, fast: bool) -> None:
        self.leave()
