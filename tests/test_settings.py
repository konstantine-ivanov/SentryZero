from dataclasses import fields
from pathlib import Path

import pytest

from sentryzero.settings import (
    _SECTIONS,
    DEFAULT_CONFIG_PATH,
    Settings,
    SettingsError,
    load_settings,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"


def test_defaults_match_spec(tmp_path):
    s = load_settings(tmp_path / "missing.toml")
    assert (s.camera.width, s.camera.height, s.camera.fps) == (1280, 720, 15.0)
    assert (s.recording.pre_roll_s, s.recording.post_roll_s, s.recording.max_clip_s) == (5.0, 10.0, 60.0)
    assert s.recording.min_free_gb == 1.0 and s.recording.record_when_disarmed is False
    assert (s.motion.analysis_width, s.motion.analysis_height) == (320, 240)
    assert (s.person.confidence, s.person.check_interval_s) == (0.5, 1.0)
    assert s.alerts.cooldown_s == 60.0 and s.power.low_battery_pct == 20
    assert s.recording.clips_dir == Path.home() / "Videos" / "SentryZero"


def test_toml_overrides_and_expands_home(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[recording]\npost_roll_s = 4\nclips_dir = "~/x"\n[camera]\ndevice = "rtsp://a"\n')
    s = load_settings(p)
    assert s.recording.post_roll_s == 4.0 and s.recording.clips_dir == Path.home() / "x"
    assert s.camera.device == "rtsp://a" and s.recording.pre_roll_s == 5.0


@pytest.mark.parametrize(
    "toml",
    [
        "[camera]\nfps = 0",
        "[recording]\npre_roll_s = -1",
        "[person]\nconfidence = 1.5",
        "[motion]\nmin_area = 0.9\nmax_area = 0.5",
        "[nope]\nx = 1",
        "[camera]\nwidht = 5",
    ],
)
def test_invalid_values_raise(tmp_path, toml):
    p = tmp_path / "c.toml"
    p.write_text(toml)
    with pytest.raises(SettingsError):
        load_settings(p)


def test_device_camera_defaults(tmp_path):
    s = load_settings(tmp_path / "missing.toml")
    assert (s.camera.source, s.camera.flip, s.camera.min_fps) == ("auto", False, 5.0)
    assert s.recording.bitrate_kbps == 2000


def test_device_camera_settings_load(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[camera]\nsource = "picamera"\nflip = true\nmin_fps = 3\n[recording]\nbitrate_kbps = 1500\n')
    s = load_settings(p)
    assert (s.camera.source, s.camera.flip, s.camera.min_fps, s.recording.bitrate_kbps) == ("picamera", True, 3.0, 1500)


@pytest.mark.parametrize("toml", [
    '[camera]\nsource = "webcam"',
    "[camera]\nsource = 1",
    "[camera]\nfps = 10\nmin_fps = 12",
    "[camera]\nmin_fps = 0",
    "[recording]\nbitrate_kbps = 0",
])
def test_invalid_device_values_raise(tmp_path, toml):
    p = tmp_path / "c.toml"
    p.write_text(toml)
    with pytest.raises(SettingsError):
        load_settings(p)


def test_example_config_documents_every_setting_with_its_default():
    text = EXAMPLE.read_text(encoding="utf-8")
    for cls in _SECTIONS.values():
        for f in fields(cls):
            assert f"{f.name} =" in text, f"{f.name} missing from config.example.toml"
    assert load_settings(EXAMPLE) == load_settings(None)


def test_still_alive_min_defaults_to_30_and_rejects_negative(tmp_path):
    assert load_settings(None).alerts.still_alive_min == 30
    p = tmp_path / "c.toml"
    p.write_text("[alerts]\nstill_alive_min = 0")
    assert load_settings(p).alerts.still_alive_min == 0     # 0 = no pinned status message
    p.write_text("[alerts]\nstill_alive_min = -1")
    with pytest.raises(SettingsError):
        load_settings(p)


def test_storage_defaults_and_validation(tmp_path):
    r = load_settings(None).recording
    assert (r.storage_limit_gb, r.min_free_gb) == (4.0, 1.0)
    bad = tmp_path / "c.toml"
    bad.write_text("[recording]\nstorage_limit_gb = 0\n")
    with pytest.raises(SettingsError, match="storage_limit_gb"):
        load_settings(bad)


def test_trigger_default_and_validation(tmp_path):
    assert load_settings(None).recording.trigger == "motion"
    bad = tmp_path / "c.toml"
    bad.write_text('[recording]\ntrigger = "pets"\n')
    with pytest.raises(SettingsError, match="trigger"):
        load_settings(bad)


def test_default_folders_use_the_new_name():
    s = Settings()
    home = Path.home()
    assert DEFAULT_CONFIG_PATH == home / ".config" / "sentryzero" / "config.toml"
    assert s.state_path == home / ".config" / "sentryzero" / "state.json"
    assert s.recording.clips_dir == home / "Videos" / "SentryZero"
    assert s.person.model_path.parent == home / ".cache" / "sentryzero"


def test_version_is_0_6_0():
    import sentryzero

    assert sentryzero.__version__ == "0.7.0"
