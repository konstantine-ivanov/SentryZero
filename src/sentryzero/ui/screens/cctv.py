"""START WATCH: OFF until the user presses ON (or sends /arm while this screen is open).

ON records on motion (or only on people) and sends person alerts (ctx.cctv runs the watch service
in a thread). The screen goes dark after the "screen off after" time; any key wakes it, and that key
does nothing else. Leaving this screen always switches watching off: it never runs unseen behind the menu.

Keep this module light: no OpenCV here. The picture for VIEW comes from the running service.
"""

from __future__ import annotations

import logging
import time

from PIL import Image, ImageDraw

from sentryzero.mute import muted_until_text
from sentryzero.ui import keys, theme
from sentryzero.ui.loading import LOADING_TICK_S, camera_error_text, draw_loading
from sentryzero.ui.screen import POP, STAY, Nav, Screen, push, replace
from sentryzero.ui.sender import NOT_READY
from sentryzero.ui.widgets import count_text, draw_soft_keys, draw_text_center, draw_toast, draw_top_bar, fit_picture
from sentryzero.ui_settings import MODE_LABELS

log = logging.getLogger(__name__)

MESSAGE_S = 3.0        # how long a note like "PHOTO SENT" stays
VIEW_S = 10.0          # VIEW shows the live picture this long (or until a key)
HUNG_EXIT_S = 3.0      # "CAMERA STOPPED" stays this long, then the app closes
HEALTH_RECHECK_S = 60.0   # the Telegram line is checked again this often while the screen is lit
TELEGRAM_LINES = {"OK": "TELEGRAM OK", "OFFLINE": "OFFLINE", "CHECKING": "TELEGRAM ...",
                  "NOT_SET": "TELEGRAM NOT SET UP", "NO_CHAT": "NO PHONE PAIRED",
                  "REJECTED": "TELEGRAM REJECTED THE TOKEN"}
MUTE_RECHECK_S = 1.0     # state.json is read at most this often for the MUTED line
PROBLEM_TITLES = {"NOT_SET": "TELEGRAM NOT SET UP", "NO_CHAT": "NO PHONE PAIRED",
                  "REJECTED": "TOKEN REJECTED"}
LINE_Y = (60, 78, 96, 114, 132)    # the small lines under the big one, centred


def start_cctv(ctx, record_only: bool) -> str:
    """Switch watching on. Returns "" or a short note for the screen when it couldn't start."""
    try:
        ctx.cctv.switch_on(record_only=record_only)
        return ""
    except Exception as exc:
        log.exception("CCTV didn't start")
        return start_note(exc)


def start_note(exc: BaseException) -> str:
    """CAMERA BUSY / CAMERA MEMORY FULL, or WATCHING DIDN'T START for anything else (e.g. the model)."""
    title = camera_error_text(exc)[0]
    return "WATCHING DIDN'T START" if title == "CAMERA DIDN'T START" else title


class CctvScreen(Screen):
    help_topic = "watch"
    title = "START WATCH"
    tick_when_covered = True     # keeps watching under any screen that covers this one (help, Telegram setup)

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.wants_dark = False
        self.tick_interval_s = 1.0
        self.message = ""
        self.finishing = False          # "FINISHING..." while CCTV stops (a clip may be closing)
        self.viewing = False
        self._view_until = 0.0
        self._now = 0.0
        self._message_until = 0.0
        self._last_key_at: float | None = None   # for the dark timer (tick time)
        self._key_seen = False
        self._was_on = False
        self._hung_at: float | None = None
        self._exited = False
        self._health_at: float | None = None
        self._muted_read_at: float | None = None
        self._muted_hm: str | None = None
        ctx.cctv.open()
        if ctx.health is not None:
            ctx.health.refresh()

    # -- helpers ------------------------------------------------------------------------------
    def _health(self) -> str:
        return self.ctx.health.current().state if self.ctx.health else "CHECKING"

    def _muted(self, status) -> str | None:
        """HH:MM the mute ends, or None. While ON the Service knows; otherwise state.json, read once a second."""
        if self.ctx.cctv.is_on and status is not None:
            return status.muted_until
        mono = time.monotonic()
        if self._muted_read_at is None or mono - self._muted_read_at >= MUTE_RECHECK_S:
            self._muted_read_at = mono
            self._muted_hm = muted_until_text(self.ctx.store.load().muted_until, time.time())
        return self._muted_hm

    def _say(self, text: str) -> None:
        self.message, self._message_until = text, self._now + MESSAGE_S

    def _screen_off_s(self) -> int:
        return self.ctx.ui_store.load().screen_off_s

    def _switch_off(self) -> None:
        self.finishing = True
        self.viewing = False
        self.tick_interval_s = 1.0
        self.ctx.show_now()             # "FINISHING..." on screen before the wait
        try:
            self.ctx.cctv.switch_off()
        finally:
            self.finishing = False

    def _end_view(self) -> None:
        self.viewing = False
        self.tick_interval_s = 1.0

    def resume(self) -> None:
        """Back from a help page: wake up, and count it as a key for the screen-off timer."""
        self.wants_dark = False
        self._key_seen = True

    # -- keys -----------------------------------------------------------------------------------
    def on_key(self, event) -> Nav:
        self._key_seen = True
        if self.wants_dark:             # a key on a dark screen only wakes it
            self.wants_dark = False
            return STAY
        if self.viewing:                # any key ends the view
            self._end_view()
            return STAY
        cctv = self.ctx.cctv
        k = event.key
        if cctv.starting and k not in (keys.SOFT5, keys.ESC):   # only BACK while CCTV starts
            return STAY
        if k in (keys.SOFT5, keys.ESC):
            if cctv.is_on or cctv.starting:   # stopping takes a moment: say so before the wait
                self.finishing = True
                self.ctx.show_now()
            cctv.close(fast=False)
            self.finishing = False
            return POP
        if k == keys.SOFT1:
            if cctv.is_on:
                self._switch_off()
                return STAY
            health = self._health()
            if health in NOT_READY:
                return push(TelegramProblemScreen(health))
            note = start_cctv(self.ctx, record_only=False)
            if note:
                self._say(note)
        elif k == keys.SOFT2 and cctv.is_on:
            self.viewing = True
            self._view_until = self._now + VIEW_S
            self.tick_interval_s = 1 / self.ctx.ui_store.load().preview_fps   # Setup -> PREVIEW SPEED
        elif k == keys.SOFT3 and cctv.is_on and not cctv.record_only:
            self._say("PHOTO SENT" if cctv.photo() else "NO PICTURE YET")
        elif k == keys.SOFT4:
            self.wants_dark = True
        return STAY

    # -- updates ----------------------------------------------------------------------------------
    def tick(self, now: float) -> bool:
        self._now = now
        cctv = self.ctx.cctv
        self._recheck_telegram(now)
        if self._last_key_at is None or self._key_seen:
            self._last_key_at, self._key_seen = now, False
        for command in cctv.take_requests():      # from the phone (/arm, /disarm)
            if command == "on" and not cctv.is_on:
                note = start_cctv(self.ctx, record_only=False)   # the phone reached us: Telegram works
                if note:
                    self._say(note)
            elif command == "off" and (cctv.is_on or cctv.starting):
                self._switch_off()
        error = cctv.take_start_error()            # a background start that failed
        if error is not None:
            self._say(start_note(error))
        if cctv.starting:                           # the moving bar; the dark timer waits
            self.tick_interval_s = LOADING_TICK_S
            return True
        if not self.viewing:
            self.tick_interval_s = 1.0
        if cctv.is_on and not self._was_on:        # switching ON counts as activity for the dark timer
            self._last_key_at = now
        self._was_on = cctv.is_on
        if cctv.hung:
            self.wants_dark = False
            if self._hung_at is None:
                self._hung_at = now
            elif now - self._hung_at >= HUNG_EXIT_S and not self._exited:
                self._exited = True
                self.ctx.exit_app(1)
            return True
        if self.message and now >= self._message_until:
            self.message = ""
        if self.viewing and (now >= self._view_until or not cctv.is_on):
            self._end_view()
        off_s = self._screen_off_s()
        if cctv.is_on and off_s and not self.viewing and now - self._last_key_at >= off_s:
            self.wants_dark = True
        return True

    def _recheck_telegram(self, now: float) -> None:
        """Keep the Telegram line true during a long watch (it was only checked on opening)."""
        if self.wants_dark or self.ctx.health is None:   # nobody sees a dark screen
            return
        if self._health_at is None:
            self._health_at = now
        elif now - self._health_at >= HEALTH_RECHECK_S:
            self._health_at = now
            self.ctx.health.refresh()

    # -- drawing ----------------------------------------------------------------------------------
    def _mode(self, status) -> str:
        """MOTION or PEOPLE: what the running watch does, else what is saved in Setup."""
        if self.ctx.cctv.is_on and status is not None:
            return "PEOPLE" if status.person_mode else "MOTION"
        return MODE_LABELS[self.ctx.ui_store.load().record_on or self.ctx.settings.recording.trigger.upper()]

    def lines(self) -> list[str]:
        """The text lines under the top bar (the first one is the big one)."""
        cctv = self.ctx.cctv
        if cctv.hung:
            return ["CAMERA STOPPED", "SENTRYZERO WILL CLOSE"]
        status = cctv.status() if cctv.is_on else None
        health = self._health()
        telegram = TELEGRAM_LINES.get(health, health)
        if health == "OK":   # a Telegram problem matters more than the mute: it never hides behind it
            muted = self._muted(status)
            if muted:
                telegram = f"MUTED UNTIL {muted}"
        mode = self._mode(status)
        if self.finishing:
            return ["FINISHING...", "STOPPING THE CAMERA" if cctv.starting else "SAVING THE LAST CLIP"]
        if cctv.starting:
            return ["STARTING...", "CAMERA AND PERSON MODEL"]
        if not cctv.is_on:
            return ["○ OFF", "PRESS ON TO WATCH", telegram, f"WATCH MODE: {mode}"]
        lines = ([f"● RECORDING · {mode}", "NO ALERTS"] if cctv.record_only
                 else [f"● WATCHING · {mode}", telegram])
        if status is not None:
            last = status.last_event
            last_text = f"LAST: {last[0][:5]} {last[1].upper()}" if last else "LAST: NONE"
            if status.person_mode and status.stay_min is not None:
                last_text = f"PERSON IN VIEW · {status.stay_min} MIN"
            lines.append(last_text)
            lines.append(f"TODAY {count_text(status.clips_today, 'CLIP')} · {count_text(status.alerts_today, 'ALERT')}")
        off_s = self._screen_off_s()
        if off_s and self._last_key_at is not None:
            left = max(0, round(off_s - (self._now - self._last_key_at)))
            lines.append(f"SCREEN OFF IN {left} S")
        return lines

    def render(self, status):
        img = theme.new_frame()
        cctv = self.ctx.cctv
        if cctv.starting:               # the bar moves from the first frame, not after a 1 s tick
            self.tick_interval_s = LOADING_TICK_S
        if self.viewing:                # any key ends the view; BACK says so
            self._draw_picture(img)
            draw_top_bar(img, self.title, status)
            draw_soft_keys(img, [None, None, None, None, "BACK"])
            return img
        draw_top_bar(img, self.title, status)
        lines = self.lines()
        big = lines[0]
        if cctv.starting and not self.finishing:
            draw_loading(img, big, self._now, y=40)
            draw_text_center(img, lines[1], 85, theme.TEXT_PX, theme.DIM)
            draw_soft_keys(img, [None, None, None, None, "BACK"])
            return img
        if big[:1] in "●○" and big[1:2] == " ":     # the state dot: orange while ON
            self._draw_state(img, big)
        else:
            ImageDraw.Draw(img).text((theme.W // 2, 36), big, font=theme.font(theme.BIG_PX),
                                     fill=theme.ORANGE if cctv.hung or self.finishing else theme.FG, anchor="mm")
        quiet = not cctv.is_on or cctv.hung or self.finishing
        d = ImageDraw.Draw(img)
        for n, (text, y) in enumerate(zip(lines[1:], LINE_Y)):
            if y == LINE_Y[-1] and self.message:      # the message covers the bottom line
                continue
            color = theme.DIM if quiet or n != 1 else theme.FG   # only LAST is white
            if text.startswith("SCREEN OFF IN"):
                color = theme.FAINT
            d.text((theme.W // 2, y), text, font=theme.font(theme.TEXT_PX), fill=color, anchor="mm")
        on = cctv.is_on
        draw_soft_keys(img, ["OFF" if on else "ON", "VIEW", "PHOTO", "DARK", "BACK"],
                       enabled=[True, on, on and not cctv.record_only, True, True])
        if self.message:
            draw_toast(img, self.message)
        return img

    def _draw_state(self, img: Image.Image, text: str) -> None:
        """"● WATCHING · MOTION" centred at 18 px, with the dot in orange while ON."""
        d = ImageDraw.Draw(img)
        f = theme.font(theme.BIG_PX)
        x = (theme.W - theme.text_width(text, theme.BIG_PX)) // 2
        d.text((x, 36), text[0], font=f, fill=theme.ORANGE if self.ctx.cctv.is_on else theme.DIM, anchor="lm")
        d.text((x + theme.text_width(text[:2], theme.BIG_PX), 36), text[2:], font=f, fill=theme.FG, anchor="lm")

    def _draw_picture(self, img: Image.Image) -> None:
        """The whole camera picture, letterboxed (BG bars at the sides or top and bottom)."""
        frame = self.ctx.cctv.latest_frame()
        if frame is None:
            draw_text_center(img, "NO PICTURE YET", 76, 13, theme.DIM)
            return
        h, w = frame.shape[:2]
        x, y, pw, ph = fit_picture(w, h)
        img.paste(Image.fromarray(frame[..., ::-1].copy()).resize((pw, ph)), (x, y))   # BGR -> RGB

    def stop(self, fast: bool) -> None:
        self.ctx.cctv.close(fast)

    def leave(self) -> None:
        """However this screen closes (BACK, or the App going back after an error), CCTV goes off:
        it never keeps running unseen behind the menu. Closing twice is harmless."""
        self.ctx.cctv.close(fast=False)

    def hurry(self) -> None:
        self.ctx.cctv.hurry()


class TelegramProblemScreen(Screen):
    """ON was pressed but alerts can't work: set up Telegram, or record without alerts."""
    help_topic = "start"

    def __init__(self, state: str):
        self.state = state
        self.title = PROBLEM_TITLES.get(state, "TELEGRAM PROBLEM")

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.message = ""

    def on_key(self, event) -> Nav:
        k = event.key
        if k == keys.SOFT1:
            from sentryzero.ui.screens.telegram_setup import TelegramScreen

            return replace(TelegramScreen())
        if k == keys.SOFT2:
            self.message = start_cctv(self.ctx, record_only=True)
            return STAY if self.message else POP
        if k in (keys.SOFT5, keys.ESC):
            return POP
        return STAY

    def render(self, status):
        img = theme.new_frame()
        draw_top_bar(img, self.title, status)
        draw_text_center(img, "ALERTS NEED TELEGRAM", 40, 13, theme.FG)
        draw_text_center(img, "SETUP: CONNECT BOT AND PHONE", 72, theme.TEXT_PX, theme.DIM)
        draw_text_center(img, "REC ONLY: CLIPS, NO ALERTS", 90, theme.TEXT_PX, theme.DIM)
        draw_soft_keys(img, ["SETUP", "REC ONLY", None, None, "BACK"])
        if self.message:
            draw_toast(img, self.message)
        return img
