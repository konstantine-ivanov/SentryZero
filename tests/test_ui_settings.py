from sentryzero.settings import RecordingSettings, Settings
from sentryzero.ui_settings import (SCREEN_OFF_STEPS, UiSettings, UiSettingsStore, apply_ui_settings,
                                  next_sensitivity, next_step)


def test_medium_is_todays_default():
    s = apply_ui_settings(Settings(), UiSettings())
    assert (s.motion.threshold, s.motion.min_area, s.person.confidence) == (25, 0.01, 0.5)


def test_high_sensitivity_and_flip_apply():
    s = apply_ui_settings(Settings(), UiSettings(sensitivity="HIGH", person_pct=70, flip=True))
    assert (s.motion.threshold, s.motion.min_area, s.person.confidence, s.camera.flip) == (18, 0.005, 0.7, True)


def test_steps_wrap():
    assert next_sensitivity("HIGH") == "LOW" and next_step(SCREEN_OFF_STEPS, 0) == 10


def test_store_round_trip_and_damaged_file(tmp_path):
    store = UiSettingsStore(tmp_path / "ui.json")
    store.save(UiSettings(sensitivity="LOW", screen_off_s=0))
    assert store.load() == UiSettings(sensitivity="LOW", screen_off_s=0)
    (tmp_path / "ui.json").write_text("{nope")
    assert store.load() == UiSettings()


def test_preview_speed_defaults_to_5_and_ignores_unknown_values(tmp_path):
    store = UiSettingsStore(tmp_path / "ui.json")
    assert store.load().preview_fps == 5
    (tmp_path / "ui.json").write_text('{"preview_fps": 7}')
    assert store.load().preview_fps == 5
    store.save(UiSettings(preview_fps=15))
    assert store.load().preview_fps == 15


def test_wrong_types_in_ui_json_fall_back_to_defaults(tmp_path):
    p = tmp_path / "ui.json"
    p.write_text('{"screen_off_s": "30", "person_pct": true, "flip": "yes", "preview_fps": 10}', encoding="utf-8")
    ui = UiSettingsStore(p).load()
    assert (ui.screen_off_s, ui.person_pct, ui.flip, ui.preview_fps) == (10, 50, None, 10)


def test_still_alive_default_and_bad_value(tmp_path):
    store = UiSettingsStore(tmp_path / "ui.json")
    assert store.load().still_alive_min == 30
    (tmp_path / "ui.json").write_text('{"still_alive_min": 7}')
    assert store.load().still_alive_min == 30
    store.save(UiSettings(still_alive_min=0))
    assert store.load().still_alive_min == 0


def test_apply_sets_still_alive():
    applied = apply_ui_settings(Settings(), UiSettings(still_alive_min=120))
    assert applied.alerts.still_alive_min == 120


def test_storage_limit_from_ui_json_wins_and_none_keeps_config():
    base = Settings(recording=RecordingSettings(storage_limit_gb=10.0))
    assert apply_ui_settings(base, UiSettings()).recording.storage_limit_gb == 10.0
    assert apply_ui_settings(base, UiSettings(storage_limit_mb=500)).recording.storage_limit_gb == 0.5


def test_storage_limit_that_is_not_a_step_is_ignored(tmp_path):
    (tmp_path / "ui.json").write_text('{"storage_limit_mb": 3000}')
    assert UiSettingsStore(tmp_path / "ui.json").load().storage_limit_mb is None


def test_record_on_from_ui_json(tmp_path):
    base = Settings(recording=RecordingSettings(trigger="person"))
    assert apply_ui_settings(base, UiSettings()).recording.trigger == "person"
    assert apply_ui_settings(base, UiSettings(record_on="MOTION")).recording.trigger == "motion"
    both = apply_ui_settings(base, UiSettings(record_on="MOTION", storage_limit_mb=500)).recording
    assert (both.trigger, both.storage_limit_gb) == ("motion", 0.5)
    (tmp_path / "ui.json").write_text('{"record_on": "BOTH"}')
    assert UiSettingsStore(tmp_path / "ui.json").load().record_on is None
