"""Stand-ins for the screen app's tests: keyboard, screen and app context."""

import tempfile
from dataclasses import replace
from pathlib import Path

from sentryzero.settings import Settings
from sentryzero.state import StateStore
from sentryzero.telegram_health import TelegramHealth
from sentryzero.ui.app import AppContext
from sentryzero.ui_settings import UiSettingsStore
from sentryzero.ui.screen import STAY, Screen
from sentryzero.ui.theme import new_frame


class FakeKeyboard:
    def __init__(self, events=None):
        self.events = list(events or [])

    def poll(self, timeout_s):
        out, self.events = self.events, []
        return out


class FakeScreen(Screen):
    def __init__(self, name="screen", on_key=None):
        self.name = name
        self.on_key_fn = on_key or (lambda e: STAY)
        self.entered = self.left = False
        self.stopped = []
        self.changed = False

    def enter(self, ctx):
        self.entered = True

    def leave(self):
        self.left = True

    def on_key(self, event):
        return self.on_key_fn(event)

    def tick(self, now):
        changed, self.changed = self.changed, False
        return changed

    def render(self, status):
        return new_frame()

    def stop(self, fast):
        self.stopped.append(fast)


class FakeHealth:
    def __init__(self, state="OK", bot_name="CamBot"):
        self.health = TelegramHealth(state, bot_name)
        self.refreshes = 0

    def current(self):
        return self.health

    def refresh(self):
        self.refreshes += 1


def fake_ctx(tmp_path=None, health="OK", clips=0, **overrides) -> AppContext:
    """An AppContext in a temporary folder.

    health: Telegram state the screens see. clips: how many empty clip files to create.
    Any other keyword replaces that AppContext field.
    """
    tmp = Path(tmp_path) if tmp_path is not None else Path(tempfile.mkdtemp())
    settings = Settings(state_path=tmp / "state.json")
    settings = replace(settings, recording=replace(settings.recording, clips_dir=tmp / "clips"))
    ctx = AppContext(settings=settings, store=StateStore(settings.state_path),
                     ui_store=UiSettingsStore(tmp / "ui.json"), health=FakeHealth(health))
    clips_dir = settings.recording.clips_dir
    clips_dir.mkdir(parents=True, exist_ok=True)
    for i in range(clips):
        (clips_dir / f"20261126-14{i:02d}00.mp4").write_bytes(b"x" * 1000)
    text_mode_calls, exits = [], []
    ctx.keyboard_text_mode = text_mode_calls.append
    ctx.exit_app = exits.append
    ctx.text_mode_calls, ctx.exits = text_mode_calls, exits
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx
