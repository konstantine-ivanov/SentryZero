"""Settings: every tunable value lives here, read from one TOML file.

A missing file means "use the defaults". See config.example.toml for every key.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


class SettingsError(ValueError):
    """The config file has an unknown key, a wrong type or a bad value."""


DEFAULT_CONFIG_PATH = Path.home() / ".config" / "sentryzero" / "config.toml"

# "auto" picks the CardputerZero's built-in camera when picamera2 finds one, else a webcam (OpenCV).
CAMERA_SOURCES = ("auto", "picamera", "opencv")
TRIGGERS = ("motion", "person")


@dataclass(frozen=True)
class CameraSettings:
    device: int | str = 0  # webcam index (0 = first camera) or a video URL/path
    width: int = 1280
    height: int = 720
    fps: float = 15.0
    source: str = "auto"  # one of CAMERA_SOURCES
    flip: bool = False  # turn the picture upside down (for an upside-down mounting)
    min_fps: float = 5.0  # CardputerZero: in the dark the camera may slow down to this to gather light


@dataclass(frozen=True)
class RecordingSettings:
    clips_dir: Path = field(default_factory=lambda: Path.home() / "Videos" / "SentryZero")
    pre_roll_s: float = 5.0
    post_roll_s: float = 10.0
    max_clip_s: float = 60.0
    min_free_gb: float = 1.0
    storage_limit_gb: float = 4.0
    trigger: str = "motion"  # one of TRIGGERS
    record_when_disarmed: bool = False
    bitrate_kbps: int = 2000  # CardputerZero hardware encoder: ~15 MB per minute


@dataclass(frozen=True)
class MotionSettings:
    analysis_width: int = 320
    analysis_height: int = 240
    threshold: int = 25
    min_area: float = 0.01
    max_area: float = 0.8
    warmup_frames: int = 10


@dataclass(frozen=True)
class PersonSettings:
    model_path: Path = field(
        default_factory=lambda: Path.home() / ".cache" / "sentryzero" / "nanodet-plus-m-1.5x-416.onnx"
    )
    confidence: float = 0.5
    check_interval_s: float = 1.0


@dataclass(frozen=True)
class AlertSettings:
    cooldown_s: float = 60.0
    still_alive_min: int = 30  # the pinned Telegram status is updated this often (minutes); 0 = no status


@dataclass(frozen=True)
class PowerSettings:
    low_battery_pct: int = 20


@dataclass(frozen=True)
class Settings:
    camera: CameraSettings = field(default_factory=CameraSettings)
    recording: RecordingSettings = field(default_factory=RecordingSettings)
    motion: MotionSettings = field(default_factory=MotionSettings)
    person: PersonSettings = field(default_factory=PersonSettings)
    alerts: AlertSettings = field(default_factory=AlertSettings)
    power: PowerSettings = field(default_factory=PowerSettings)
    state_path: Path = field(default_factory=lambda: Path.home() / ".config" / "sentryzero" / "state.json")


_SECTIONS: dict[str, type] = {
    "camera": CameraSettings,
    "recording": RecordingSettings,
    "motion": MotionSettings,
    "person": PersonSettings,
    "alerts": AlertSettings,
    "power": PowerSettings,
}


def load_settings(path: Path | None) -> Settings:
    """Read settings from `path`. A missing file (or None) gives all defaults."""
    if path is None or not Path(path).exists():
        return _validate(Settings())
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(f"{path}: not valid TOML ({exc})") from exc

    defaults = Settings()
    sections: dict[str, Any] = {}
    state_path = defaults.state_path
    for name, value in data.items():
        if name == "state_path":
            state_path = _coerce("state_path", value, defaults.state_path)
        elif name in _SECTIONS:
            if not isinstance(value, dict):
                raise SettingsError(f"[{name}] must be a section")
            sections[name] = _build(name, _SECTIONS[name], value, getattr(defaults, name))
        else:
            raise SettingsError(f"Unknown section [{name}]")
    return _validate(Settings(state_path=state_path, **sections))


def _build(section: str, cls: type, values: dict[str, Any], default_obj: Any) -> Any:
    known = {f.name for f in fields(cls)}
    kwargs = {}
    for key, value in values.items():
        if key not in known:
            raise SettingsError(f"Unknown key '{key}' in [{section}]")
        kwargs[key] = _coerce(f"{section}.{key}", value, getattr(default_obj, key))
    return cls(**kwargs)


def _coerce(name: str, value: Any, default: Any) -> Any:
    """Convert a TOML value to the type of the default, or raise SettingsError."""
    if name == "camera.device":
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise SettingsError(f"{name} must be a camera number or a text URL/path")
        return value
    if isinstance(default, str):
        if not isinstance(value, str):
            raise SettingsError(f"{name} must be text in quotes")
        return value
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise SettingsError(f"{name} must be true or false")
        return value
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingsError(f"{name} must be a whole number")
        return value
    if isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SettingsError(f"{name} must be a number")
        return float(value)
    if isinstance(default, Path):
        if not isinstance(value, str):
            raise SettingsError(f"{name} must be a text path")
        return Path(value).expanduser()
    raise SettingsError(f"{name}: unsupported setting")  # pragma: no cover


def _validate(s: Settings) -> Settings:
    def check(ok: bool, message: str) -> None:
        if not ok:
            raise SettingsError(message)

    check(s.camera.width > 0 and s.camera.height > 0, "camera.width and camera.height must be > 0")
    check(s.camera.fps > 0, "camera.fps must be > 0")
    check(s.camera.source in CAMERA_SOURCES,
          f"camera.source must be one of {', '.join(repr(c) for c in CAMERA_SOURCES)}")
    check(0 < s.camera.min_fps <= s.camera.fps, "camera.min_fps must be > 0 and not more than camera.fps")
    check(s.recording.bitrate_kbps > 0, "recording.bitrate_kbps must be > 0")
    for section in (s.recording, s.person, s.alerts):
        for f in fields(section):
            if f.name.endswith("_s"):
                check(getattr(section, f.name) >= 0, f"{f.name} must be >= 0")
    check(s.recording.min_free_gb >= 0, "recording.min_free_gb must be >= 0")
    check(s.recording.storage_limit_gb > 0, "recording.storage_limit_gb must be > 0")
    check(s.recording.trigger in TRIGGERS, 'recording.trigger must be "motion" or "person"')
    check(s.alerts.still_alive_min >= 0, "alerts.still_alive_min must be >= 0 (0 = off)")
    check(0 < s.person.confidence <= 1, "person.confidence must be between 0 and 1")
    check(0 < s.motion.min_area < s.motion.max_area <= 1,
          "motion areas must satisfy 0 < min_area < max_area <= 1")
    check(s.motion.analysis_width > 0 and s.motion.analysis_height > 0, "motion analysis size must be > 0")
    check(0 <= s.power.low_battery_pct <= 100, "power.low_battery_pct must be 0-100")
    return s
