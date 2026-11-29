"""Settings changed on the device (Setup screen), kept apart from config.toml.

config.toml stays the user's own file: the app never writes it. What the Setup screen changes
is saved in ui.json next to the state file and applied on top of config.toml's settings.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Sequence

from sentryzero.settings import Settings

log = logging.getLogger(__name__)

# name -> (pixel change threshold 0-255, share of the picture that must change)
SENSITIVITY = {"LOW": (35, 0.03), "MEDIUM": (25, 0.01), "HIGH": (18, 0.005)}
SENSITIVITY_ORDER = ("LOW", "MEDIUM", "HIGH")
PERSON_STEPS = (30, 50, 70)          # % sure before a person alert
SCREEN_OFF_STEPS = (10, 30, 60, 0)   # seconds before the CCTV screen goes dark; 0 = never
PREVIEW_FPS_STEPS = (5, 10, 15)      # live picture (Test camera, VIEW): pictures a second
STILL_ALIVE_STEPS = (15, 30, 60, 120, 0)   # minutes between pinned-status updates; 0 = off
RECORD_ON_VALUES = ("MOTION", "PERSON")
MODE_LABELS = {"MOTION": "MOTION", "PERSON": "PEOPLE"}   # what the screens say; the saved value stays PERSON
STORAGE_LIMIT_STEPS_MB = (500, 1000, 2000, 4000, 8000, 16000, 32000)   # most space the clips may use


@dataclass
class UiSettings:
    sensitivity: str = "MEDIUM"      # MEDIUM = the values config.toml defaults to
    person_pct: int = 50
    flip: bool | None = None         # None: use config.toml's camera.flip
    screen_off_s: int = 10
    preview_fps: int = 5             # 5 = the approved low-power default; the camera gives 15
    still_alive_min: int = 30        # pinned Telegram status update interval; 0 = no status
    storage_limit_mb: int | None = None   # None: use config.toml's recording.storage_limit_gb
    record_on: str | None = None          # "MOTION" / "PERSON"; None: use config.toml's recording.trigger


_FIELD_TYPES = {"sensitivity": (str,), "person_pct": (int,), "flip": (bool, type(None)),
                "screen_off_s": (int,), "preview_fps": (int,), "still_alive_min": (int,),
                "storage_limit_mb": (int, type(None)), "record_on": (str, type(None))}


class UiSettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> UiSettings:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            ui = UiSettings(**{k: data[k] for k in asdict(UiSettings()) if k in data})
        except FileNotFoundError:
            return UiSettings()
        except (ValueError, TypeError, OSError) as exc:
            log.warning("Ignoring damaged %s (%s); using defaults", self.path, exc)
            return UiSettings()
        defaults = UiSettings()
        for name, kinds in _FIELD_TYPES.items():   # a hand-edited "30" or true must not crash a screen
            value = getattr(ui, name)
            if not isinstance(value, kinds) or (isinstance(value, bool) and bool not in kinds):
                setattr(ui, name, getattr(defaults, name))
        if ui.sensitivity not in SENSITIVITY:
            ui.sensitivity = "MEDIUM"
        if ui.preview_fps not in PREVIEW_FPS_STEPS:
            ui.preview_fps = PREVIEW_FPS_STEPS[0]
        if ui.still_alive_min not in STILL_ALIVE_STEPS:
            ui.still_alive_min = UiSettings().still_alive_min
        if ui.storage_limit_mb not in (None, *STORAGE_LIMIT_STEPS_MB):
            ui.storage_limit_mb = None
        if ui.record_on not in (None, *RECORD_ON_VALUES):
            ui.record_on = None
        return ui

    def save(self, ui: UiSettings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(ui), indent=2), encoding="utf-8")
        tmp.replace(self.path)


def apply_ui_settings(settings: Settings, ui: UiSettings) -> Settings:
    threshold, min_area = SENSITIVITY.get(ui.sensitivity, SENSITIVITY["MEDIUM"])
    camera = settings.camera if ui.flip is None else replace(settings.camera, flip=ui.flip)
    recording = settings.recording
    if ui.storage_limit_mb is not None:
        recording = replace(recording, storage_limit_gb=ui.storage_limit_mb / 1000)
    if ui.record_on is not None:
        recording = replace(recording, trigger=ui.record_on.lower())
    return replace(settings,
                   motion=replace(settings.motion, threshold=threshold, min_area=min_area),
                   person=replace(settings.person, confidence=ui.person_pct / 100),
                   alerts=replace(settings.alerts, still_alive_min=ui.still_alive_min),
                   recording=recording,
                   camera=camera)


def next_step(steps: Sequence, current):
    """The value after `current` in `steps`, wrapping around (the first one if unknown)."""
    try:
        return steps[(list(steps).index(current) + 1) % len(steps)]
    except ValueError:
        return steps[0]


def next_sensitivity(name: str) -> str:
    return next_step(SENSITIVITY_ORDER, name)
