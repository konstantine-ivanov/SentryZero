"""Setup → Telegram: enter the bot token, pair a phone, see the paired chats.

Talking to Telegram takes time, so it runs in a background thread (unless ctx.threaded is
False, in tests) and the screen picks up the result on its next tick.
"""

from __future__ import annotations

import logging
import threading

from sentryzero.bot import CommandRouter
from sentryzero.pairing import PairingCodes
from sentryzero.telegram import TelegramAuthError, TelegramError
from sentryzero.ui import keys
from sentryzero.ui.screen import POP, STAY, Nav, Screen, push
from sentryzero.ui.theme import DIM, FAINT, ORANGE, W, clip_text, new_frame
from sentryzero.ui.widgets import ListItem, draw_list, draw_soft_keys, draw_text_center, draw_top_bar

log = logging.getLogger(__name__)

MAX_TOKEN_CHARS = 100


def _run(ctx, target) -> None:
    if getattr(ctx, "threaded", True):
        threading.Thread(target=target, daemon=True).start()
    else:
        target()


class TelegramScreen(Screen):
    help_topic = "start"
    title = "TELEGRAM"

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.selected = 0

    def items(self) -> list[ListItem]:
        state = self.ctx.store.load()
        health = self.ctx.health.current() if self.ctx.health else None
        name = health.bot_name if health else ""
        token_detail = (f"Bot @{name}" if name else "Bot token saved") if state.bot_token \
            else "Type the token from @BotFather"
        pair_detail = "Shows a code for /pair" if state.bot_token else "Set the bot token first"
        chats = ", ".join(str(c) for c in state.chat_ids) or "None yet"
        return [ListItem("BOT TOKEN", "SET" if state.bot_token else "NOT SET", token_detail),
                ListItem("PAIR A PHONE", "", pair_detail),
                ListItem("PAIRED CHATS", str(len(state.chat_ids)), chats)]

    def on_key(self, event) -> Nav:
        k = event.key
        if k in (keys.SOFT1, keys.UP):
            self.selected = (self.selected - 1) % 3
        elif k in (keys.SOFT2, keys.DOWN):
            self.selected = (self.selected + 1) % 3
        elif k in (keys.SOFT3, keys.OK):
            if self.selected == 0:
                return push(TokenEntryScreen())
            if self.selected == 1 and self.ctx.store.load().bot_token:
                return push(PairingScreen())
        elif k in (keys.SOFT5, keys.ESC):
            return POP
        return STAY

    def tick(self, now: float) -> bool:
        return True

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        draw_list(img, self.items(), self.selected)
        draw_soft_keys(img, ["UP", "DOWN", "OPEN" if self.selected < 2 else None, None, "BACK"])
        return img


class TokenEntryScreen(Screen):
    """Type the bot token. Keys 4-8 type digits here, so there are no buttons: OK saves, ESC cancels."""
    help_topic = "start"
    title = "BOT TOKEN"

    def enter(self, ctx) -> None:
        super().enter(ctx)
        ctx.keyboard_text_mode(True)
        self.text = ""
        self.message = "TYPE THE TOKEN, OK TO SAVE"
        self.done = False
        self._checking = False
        self._result: tuple | None = None

    def pause(self) -> None:
        self.ctx.keyboard_text_mode(False)      # a help page covers this screen

    def resume(self) -> None:
        self.ctx.keyboard_text_mode(True)

    def leave(self) -> None:
        self.ctx.keyboard_text_mode(False)

    def stop(self, fast: bool) -> None:
        self.ctx.keyboard_text_mode(False)

    def on_key(self, event) -> Nav:
        if self.done or event.key == keys.ESC:
            return POP
        if self._checking:
            return STAY
        if event.key == keys.CHAR and event.char and len(self.text) < MAX_TOKEN_CHARS:
            self.text += event.char
        elif event.key == keys.DEL:
            self.text = self.text[:-1]
        elif event.key == keys.OK and self.text.strip():
            self._checking = True
            self.message = "CHECKING..."
            token = self.text.strip()
            _run(self.ctx, lambda: self._check(token))
        return STAY

    def _check(self, token: str) -> None:
        try:
            me = self.ctx.make_client(token).get_me()
            self._result = ("ok", token, (me or {}).get("username", ""))
        except TelegramAuthError:
            self._result = ("rejected", token, "")
        except TelegramError:
            self._result = ("offline", token, "")
        except Exception:
            log.exception("Token check failed")
            self._result = ("offline", token, "")

    def tick(self, now: float) -> bool:
        result, self._result = self._result, None
        if result is not None:
            self._checking = False
            outcome, token, name = result
            if outcome == "ok":
                # a new bot means pairing again
                self.ctx.store.update(lambda s: (setattr(s, "bot_token", token), setattr(s, "chat_ids", [])))
                if self.ctx.health:
                    self.ctx.health.refresh()
                self.message = f"TOKEN OK · @{name}" if name else "TOKEN OK"
                self.done = True
            elif outcome == "rejected":
                self.message = "TOKEN REJECTED"
            else:
                self.message = "NO INTERNET, TRY AGAIN"
        return True   # also blinks the cursor

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        shown = self.text[-26:] + ("_" if not self.done else "")
        draw_text_center(img, shown or "_", 60, 13)
        color = ORANGE if "REJECTED" in self.message or "TRY AGAIN" in self.message else DIM
        draw_text_center(img, clip_text(self.message, 12, W - 12), 95, 12, color)
        draw_text_center(img, "PRESS ANY KEY" if self.done else "OK SAVE · ESC CANCEL", 147, 12, DIM)
        return img


class _PairingActions:
    """What the bot may do during pairing: only add the chat that sends the right code."""

    def __init__(self, store):
        self.store = store

    def arm(self) -> None: ...
    def disarm(self) -> None: ...

    def snapshot(self):
        return None

    def status_text(self) -> str:
        return "SentryZero is being set up."

    def mute(self, minutes: int) -> str:
        return self.status_text()

    def unmute(self) -> str:
        return self.status_text()

    def authorized_chats(self) -> set[int]:
        return set(self.store.load().chat_ids)

    def add_chat(self, chat_id: int) -> None:
        def add(s):
            if chat_id not in s.chat_ids:
                s.chat_ids.append(chat_id)

        self.store.update(add)


class PairingScreen(Screen):
    """Shows a 6-digit code; the phone sends /pair <code> to the bot (valid 10 minutes)."""
    help_topic = "start"
    title = "PAIR A PHONE"

    def __init__(self, pairing: PairingCodes | None = None):
        self._pairing = pairing or PairingCodes()

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.code = self._pairing.open()
        self.paired = False
        self._before = set(ctx.store.load().chat_ids)
        self._router = CommandRouter(self._pairing, _PairingActions(ctx.store))
        self._client = None
        self._offset = None
        self._stop = threading.Event()
        if getattr(ctx, "threaded", True):
            threading.Thread(target=self._loop, name="pairing", daemon=True).start()

    def _loop(self) -> None:
        while not self._stop.is_set() and not self.paired and self._pairing.active:
            try:
                self.poll_once()
            except TelegramError as exc:
                log.warning("Telegram unreachable during pairing (%s)", exc)
                self._stop.wait(2)
            except Exception:
                log.exception("Pairing poll failed")
                self._stop.wait(2)

    def poll_once(self) -> None:
        if self._client is None:
            self._client = self.ctx.make_client(self.ctx.store.load().bot_token)
        for update in self._client.get_updates(offset=self._offset, timeout_s=5):
            self._offset = update["update_id"] + 1
            for reply in self._router.handle_update(update):
                if reply.text is not None:
                    try:
                        self._client.send_message(reply.chat_id, reply.text)
                    except TelegramError as exc:
                        log.warning("Couldn't reply during pairing: %s", exc)
        if set(self.ctx.store.load().chat_ids) - self._before:
            self.paired = True

    def leave(self) -> None:
        self._stop.set()
        self._pairing.close()

    def stop(self, fast: bool) -> None:
        self.leave()

    def on_key(self, event) -> Nav:
        if event.key in (keys.ESC, keys.SOFT5, keys.OK) or self.paired:
            return POP
        return STAY

    def tick(self, now: float) -> bool:
        return True

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        health = self.ctx.health.current() if self.ctx.health else None
        bot = f"@{health.bot_name}" if health and health.bot_name else "YOUR BOT"
        if self.paired:
            draw_text_center(img, "PAIRED", 60, 18, ORANGE)
            draw_text_center(img, "PRESS ANY KEY", 100, 12, DIM)
        elif not self._pairing.active:
            draw_text_center(img, "CODE EXPIRED", 60, 16)
            draw_text_center(img, "GO BACK AND TRY AGAIN", 100, 12, DIM)
        else:
            draw_text_center(img, self.code, 45, 28)
            draw_text_center(img, f"SEND /pair {self.code}", 95, 12)
            draw_text_center(img, clip_text(f"TO {bot}", 12, W - 12), 113, 12, DIM)
        draw_soft_keys(img, [None, None, None, None, "BACK"])
        return img
