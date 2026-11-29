"""Setup: Telegram, motion sensitivity, person check, flip, screen-off time, still-alive message, storage.

Changes are saved straight away in ui.json (config.toml is never written).
"""

from __future__ import annotations

from pathlib import Path

from sentryzero.clips import delete_all, list_clips
from sentryzero.storage import clips_bytes, existing_parent, free_bytes
from sentryzero.ui import keys
from sentryzero.ui.screen import POP, STAY, Nav, Screen, push
from sentryzero.ui.theme import DIM, ORANGE, new_frame
from sentryzero.ui.widgets import ListItem, count_text, draw_list, draw_soft_keys, draw_text_center, draw_top_bar
from sentryzero.ui_settings import (PERSON_STEPS, MODE_LABELS, RECORD_ON_VALUES, PREVIEW_FPS_STEPS, SCREEN_OFF_STEPS, STILL_ALIVE_STEPS,
                                  STORAGE_LIMIT_STEPS_MB, next_sensitivity, next_step)

TELEGRAM, SENSITIVITY, PERSON, FLIP, PREVIEW, SCREEN_OFF, STILL_ALIVE, WATCH_MODE, STORAGE_LIMIT, STORAGE = range(10)
COUNT = 10
OPENS = (TELEGRAM, STORAGE)   # these open another screen; the rest change their value

DETAILS = {
    SENSITIVITY: "How much must change to record",
    PERSON: "How sure before an alert",
    FLIP: "For upside-down mounting",
    PREVIEW: "Live picture speed; faster uses power",
    SCREEN_OFF: "START WATCH screen goes dark after this",
    STILL_ALIVE: "Pinned Telegram status: how often",
    WATCH_MODE: {"MOTION": "Any movement starts a recording", "PERSON": "People only; people on screens count"},
    STORAGE_LIMIT: "oldest deleted past this",
    STORAGE: "Open to delete all clips",
}


class SetupScreen(Screen):
    help_topic = "watch"
    title = "SETUP"

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.selected = 0
        self._refresh_used()

    def _refresh_used(self) -> None:
        self._used_bytes = clips_bytes(self.ctx.settings.recording.clips_dir)

    def _limit_mb(self, ui) -> int:
        if ui.storage_limit_mb is not None:
            return ui.storage_limit_mb
        return round(self.ctx.settings.recording.storage_limit_gb * 1000)

    def items(self) -> list[ListItem]:
        ctx = self.ctx
        ui = ctx.ui_store.load()
        state = ctx.store.load()
        health = ctx.health.current() if ctx.health else None
        if not state.bot_token:
            tg_value, tg_detail = "NOT SET", "Enter your bot token"
        else:
            tg_value = f"PAIRED {len(state.chat_ids)}"
            name = health.bot_name if health else ""
            tg_detail = f"Bot @{name} · pair a phone" if name else "Bot set · pair a phone"
        flip = ui.flip if ui.flip is not None else ctx.settings.camera.flip
        free_gb = free_bytes(existing_parent(ctx.settings.recording.clips_dir)) / 10**9
        if ui.storage_limit_mb is None:
            limit_text = f"{self.ctx.settings.recording.storage_limit_gb:g} GB"
        else:
            mb = ui.storage_limit_mb
            limit_text = "500 MB" if mb == 500 else f"{mb // 1000} GB"
        record_on = ui.record_on or ctx.settings.recording.trigger.upper()
        limit_detail = f"{self._used_bytes / 10**9:.1f} GB used · {DETAILS[STORAGE_LIMIT]}"
        return [
            ListItem("TELEGRAM", tg_value, tg_detail),
            ListItem("MOTION SENSITIVITY", ui.sensitivity, DETAILS[SENSITIVITY]),
            ListItem("PERSON CHECK", f"{ui.person_pct}%", DETAILS[PERSON]),
            ListItem("FLIP PICTURE", "ON" if flip else "OFF", DETAILS[FLIP]),
            ListItem("PREVIEW SPEED", f"{ui.preview_fps} FPS", DETAILS[PREVIEW]),
            ListItem("SCREEN OFF AFTER", f"{ui.screen_off_s} S" if ui.screen_off_s else "NEVER", DETAILS[SCREEN_OFF]),
            ListItem("STILL-ALIVE MSG", f"{ui.still_alive_min} MIN" if ui.still_alive_min else "OFF",
                     DETAILS[STILL_ALIVE]),
            ListItem("WATCH MODE", MODE_LABELS[record_on], DETAILS[WATCH_MODE][record_on]),
            ListItem("STORAGE LIMIT", limit_text, limit_detail),
            ListItem("STORAGE", f"{free_gb:.0f} GB FREE", DETAILS[STORAGE]),
        ]

    def on_key(self, event) -> Nav:
        k = event.key
        if k in (keys.SOFT1, keys.UP):
            self.selected = (self.selected - 1) % COUNT
        elif k in (keys.SOFT2, keys.DOWN):
            self.selected = (self.selected + 1) % COUNT
        elif k in (keys.SOFT3, keys.OK):
            return self._activate()
        elif k in (keys.SOFT5, keys.ESC):
            return POP
        return STAY

    def _activate(self) -> Nav:
        if self.selected == TELEGRAM:
            from sentryzero.ui.screens.telegram_setup import TelegramScreen
            return push(TelegramScreen())
        if self.selected == STORAGE:
            return push(DeleteAllScreen())
        ui = self.ctx.ui_store.load()
        if self.selected == SENSITIVITY:
            ui.sensitivity = next_sensitivity(ui.sensitivity)
        elif self.selected == PERSON:
            ui.person_pct = next_step(PERSON_STEPS, ui.person_pct)
        elif self.selected == FLIP:
            current = ui.flip if ui.flip is not None else self.ctx.settings.camera.flip
            ui.flip = not current
        elif self.selected == PREVIEW:
            ui.preview_fps = next_step(PREVIEW_FPS_STEPS, ui.preview_fps)
        elif self.selected == SCREEN_OFF:
            ui.screen_off_s = next_step(SCREEN_OFF_STEPS, ui.screen_off_s)
        elif self.selected == STILL_ALIVE:
            ui.still_alive_min = next_step(STILL_ALIVE_STEPS, ui.still_alive_min)
        elif self.selected == WATCH_MODE:
            ui.record_on = next_step(RECORD_ON_VALUES, ui.record_on or self.ctx.settings.recording.trigger.upper())
        elif self.selected == STORAGE_LIMIT:
            ui.storage_limit_mb = next_step(STORAGE_LIMIT_STEPS_MB, self._limit_mb(ui))
        self.ctx.ui_store.save(ui)
        self._refresh_used()
        return STAY

    def tick(self, now: float) -> bool:
        return True

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        draw_list(img, self.items(), self.selected)
        draw_soft_keys(img, ["UP", "DOWN", "OPEN" if self.selected in OPENS else "CHANGE", None, "BACK"])
        return img


class DeleteAllScreen(Screen):
    """Storage: delete every clip, after pressing del twice."""
    help_topic = "clips"
    title = "STORAGE"

    def enter(self, ctx) -> None:
        super().enter(ctx)
        self.armed = False
        self.deleted: int | None = None

    def on_key(self, event) -> Nav:
        if event.key in (keys.ESC, keys.SOFT5):
            return POP
        if event.key == keys.DEL and self.deleted is None:
            if self.armed:
                self.deleted = delete_all(self.ctx.settings.recording.clips_dir)
            self.armed = not self.armed
        else:
            self.armed = False
        return STAY

    def render(self, status):
        img = new_frame()
        draw_top_bar(img, self.title, status)
        if self.deleted is not None:
            draw_text_center(img, f"DELETED {count_text(self.deleted, 'CLIP')}", 70, 13)
        else:
            count = len(list_clips(self.ctx.settings.recording.clips_dir))
            draw_text_center(img, f"DELETE ALL {count_text(count, 'CLIP')}?", 55, 13)
            draw_text_center(img, "PRESS DEL AGAIN" if self.armed else "PRESS DEL TWICE", 85, 12,
                             ORANGE if self.armed else DIM)
        draw_soft_keys(img, [None, None, None, None, "BACK"])
        return img
