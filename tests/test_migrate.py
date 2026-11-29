import subprocess
import sys
from pathlib import Path

from sentryzero import migrate
from sentryzero.migrate import move_old_folders


def make(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_moves_all_three_old_folders_and_leaves_nothing(tmp_path):
    make(tmp_path / ".config/zerocctv/state.json", '{"bot_token": "1:a", "chat_ids": [5]}')
    make(tmp_path / ".config/zerocctv/ui.json", "{}")
    make(tmp_path / "zerocctv/clips/20261101-120000.mp4", "v")
    make(tmp_path / ".cache/zerocctv/model.onnx", "m")
    lines = move_old_folders(tmp_path)
    assert (tmp_path / ".config/sentryzero/state.json").read_text().startswith('{"bot_token"')
    assert (tmp_path / "Videos/SentryZero/20261101-120000.mp4").exists()
    assert (tmp_path / ".cache/sentryzero/model.onnx").exists()
    assert not any((tmp_path / p).exists() for p in (".config/zerocctv", "zerocctv", ".cache/zerocctv"))
    assert len(lines) == 3 and all(l.startswith("Moved ") for l in lines)


def test_nothing_old_means_nothing_happens(tmp_path):
    assert move_old_folders(tmp_path) == [] and list(tmp_path.iterdir()) == []


def test_both_exist_merges_clips_and_deletes_the_rest(tmp_path):
    make(tmp_path / "zerocctv/clips/20261101-120000.mp4", "old")
    make(tmp_path / "zerocctv/clips/20261101-120000.jpg", "j")
    make(tmp_path / "zerocctv/clips/20261102-120000.mp4", "dup-old")
    make(tmp_path / "zerocctv/clips/20261102-120000.jpg", "dup-old-jpg")
    make(tmp_path / "zerocctv/clips/20261102-120000.sent", "dup-old-sent")
    make(tmp_path / "Videos/SentryZero/20261102-120000.mp4", "dup-new")
    make(tmp_path / "Videos/SentryZero/20261102-120000.jpg", "dup-new-jpg")
    make(tmp_path / ".config/zerocctv/state.json", "old")
    make(tmp_path / ".config/sentryzero/state.json", "new")
    lines = move_old_folders(tmp_path)
    new = tmp_path / "Videos/SentryZero"
    assert (new / "20261101-120000.mp4").read_text() == "old" and (new / "20261101-120000.jpg").exists()
    # the new clip keeps its own name and snapshot; the different old clip is kept under a free name
    assert (new / "20261102-120000.mp4").read_text() == "dup-new"
    assert (new / "20261102-120000.jpg").read_text() == "dup-new-jpg"
    assert not (new / "20261102-120000.sent").exists()
    assert (new / "20261102-120000-1.mp4").read_text() == "dup-old"
    assert (new / "20261102-120000-1.jpg").read_text() == "dup-old-jpg"
    assert (new / "20261102-120000-1.sent").read_text() == "dup-old-sent"
    assert (tmp_path / ".config/sentryzero/state.json").read_text() == "new"
    assert not (tmp_path / "zerocctv").exists() and not (tmp_path / ".config/zerocctv").exists()
    assert any(l.startswith("Merged 2 clips from ") for l in lines)


def test_different_clip_takes_the_next_free_number(tmp_path):
    make(tmp_path / "zerocctv/clips/a.mp4", "old")
    make(tmp_path / "Videos/SentryZero/a.mp4", "new")
    make(tmp_path / "Videos/SentryZero/a-1.mp4", "new1")
    move_old_folders(tmp_path)
    new = tmp_path / "Videos/SentryZero"
    assert [(new / n).read_text() for n in ("a.mp4", "a-1.mp4", "a-2.mp4")] == ["new", "new1", "old"]


def test_identical_old_clip_is_dropped_not_duplicated(tmp_path):
    make(tmp_path / "zerocctv/clips/a.mp4", "same")
    make(tmp_path / "Videos/SentryZero/a.mp4", "same")
    move_old_folders(tmp_path)
    assert sorted(p.name for p in (tmp_path / "Videos/SentryZero").iterdir()) == ["a.mp4"]
    assert not (tmp_path / "zerocctv").exists()


def test_config_naming_the_old_clips_folder_is_respected(tmp_path):
    make(tmp_path / ".config/zerocctv/config.toml",
         f'[recording]\nclips_dir = "{(tmp_path / "zerocctv/clips").as_posix()}"\n')
    make(tmp_path / "zerocctv/clips/20261101-120000.mp4", "v")
    lines = move_old_folders(tmp_path)
    assert (tmp_path / "zerocctv/clips/20261101-120000.mp4").exists()
    assert (tmp_path / ".config/sentryzero/config.toml").exists()
    assert any(l.startswith("Kept ") for l in lines)


def test_invalid_config_does_not_stop_the_other_moves(tmp_path):
    make(tmp_path / ".config/zerocctv/config.toml", "this is [not toml")
    make(tmp_path / "zerocctv/clips/20261101-120000.mp4", "v")
    make(tmp_path / ".cache/zerocctv/model.onnx", "m")
    move_old_folders(tmp_path)
    assert (tmp_path / "Videos/SentryZero/20261101-120000.mp4").exists()
    assert (tmp_path / ".cache/sentryzero/model.onnx").exists()


def test_old_folder_with_other_files_is_kept(tmp_path):
    make(tmp_path / "zerocctv/clips/20261101-120000.mp4", "v")
    make(tmp_path / "zerocctv/notes.txt", "n")
    lines = move_old_folders(tmp_path)
    assert (tmp_path / "zerocctv/notes.txt").exists() and not (tmp_path / "zerocctv/clips").exists()
    assert any(l.startswith("Kept ") for l in lines)


def test_a_failing_move_never_deletes_and_never_stops_the_app(tmp_path, monkeypatch):
    make(tmp_path / ".config/zerocctv/state.json", "s")

    def boom(*a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(migrate.os, "replace", boom)
    lines = move_old_folders(tmp_path)
    assert (tmp_path / ".config/zerocctv/state.json").read_text() == "s"
    assert lines and lines[0].startswith("Couldn't")


def test_migration_module_is_light():
    code = ("import sys; import sentryzero.migrate;"
            "print(any(m in sys.modules for m in ('cv2', 'numpy', 'picamera2', 'sentryzero.service')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False"


def test_cli_moves_old_folders_before_reading_settings(tmp_path, monkeypatch):
    from pathlib import Path
    from sentryzero import cli
    from sentryzero.settings import SettingsError
    (tmp_path / ".config/zerocctv").mkdir(parents=True)
    (tmp_path / ".config/zerocctv/state.json").write_text("{}")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    from sentryzero.migrate import move_old_folders
    monkeypatch.setattr(cli, "move_old_folders", move_old_folders)
    seen = []

    def stub(path):
        seen.append((tmp_path / ".config/sentryzero/state.json").exists())
        raise SettingsError("stop")
    monkeypatch.setattr(cli, "load_settings", stub)
    cli.main(["run"])
    assert seen == [True]


def test_identical_clip_keeps_sidecars_only_the_old_folder_has(tmp_path):
    make(tmp_path / "zerocctv/clips/a.mp4", "same")
    make(tmp_path / "zerocctv/clips/a.jpg", "j")
    make(tmp_path / "zerocctv/clips/a.sent", "s")
    make(tmp_path / "zerocctv/clips/orphan.jpg", "o")
    make(tmp_path / "Videos/SentryZero/a.mp4", "same")
    move_old_folders(tmp_path)
    new = tmp_path / "Videos/SentryZero"
    assert (new / "a.mp4").read_text() == "same"
    assert all((new / n).exists() for n in ("a.jpg", "a.sent", "orphan.jpg"))
    assert not (tmp_path / "zerocctv").exists()


def test_different_clip_does_not_lend_its_sidecars_to_the_new_one(tmp_path):
    make(tmp_path / "zerocctv/clips/a.mp4", "old")
    make(tmp_path / "zerocctv/clips/a.jpg", "j")
    make(tmp_path / "zerocctv/clips/a.sent", "s")
    make(tmp_path / "Videos/SentryZero/a.mp4", "new")
    move_old_folders(tmp_path)
    new = tmp_path / "Videos/SentryZero"
    assert not (new / "a.jpg").exists() and not (new / "a.sent").exists()
    assert (new / "a-1.mp4").read_text() == "old" and (new / "a-1.jpg").exists() and (new / "a-1.sent").exists()


def test_second_start_finishes_an_interrupted_merge(tmp_path):
    make(tmp_path / "Videos/SentryZero/a.mp4", "v")
    make(tmp_path / "zerocctv/clips/a.jpg", "j")
    make(tmp_path / "zerocctv/clips/a.sent", "s")
    move_old_folders(tmp_path)
    assert (tmp_path / "Videos/SentryZero/a.jpg").exists() and (tmp_path / "Videos/SentryZero/a.sent").exists()
    assert not (tmp_path / "zerocctv").exists()


def test_both_exist_settings_and_model_are_merged_not_discarded(tmp_path):
    make(tmp_path / ".config/zerocctv/state.json", "s")
    make(tmp_path / ".config/sentryzero/ui.json", "u")
    make(tmp_path / ".cache/zerocctv/model.onnx", "m")
    make(tmp_path / ".cache/sentryzero/model.onnx.part", "p")
    move_old_folders(tmp_path)
    assert (tmp_path / ".config/sentryzero/state.json").read_text() == "s"
    assert (tmp_path / ".config/sentryzero/ui.json").read_text() == "u"
    assert (tmp_path / ".cache/sentryzero/model.onnx").read_text() == "m"
    assert not (tmp_path / ".config/zerocctv").exists() and not (tmp_path / ".cache/zerocctv").exists()


def _cfg(tmp_path, body):
    make(tmp_path / ".config/zerocctv/config.toml", body)


def test_config_naming_the_old_model_keeps_the_old_cache(tmp_path):
    _cfg(tmp_path, f'[person]\nmodel_path = "{(tmp_path / ".cache/zerocctv/m.onnx").as_posix()}"\n')
    make(tmp_path / ".cache/zerocctv/m.onnx", "m")
    lines = move_old_folders(tmp_path)
    assert (tmp_path / ".cache/zerocctv/m.onnx").exists() and not (tmp_path / ".cache/sentryzero/m.onnx").exists()
    assert any(l.startswith("Kept ") for l in lines)


def test_config_naming_the_old_state_keeps_the_old_settings_folder(tmp_path):
    _cfg(tmp_path, f'state_path = "{(tmp_path / ".config/zerocctv/state.json").as_posix()}"\n')
    make(tmp_path / ".config/zerocctv/state.json", "s")
    lines = move_old_folders(tmp_path)
    assert (tmp_path / ".config/zerocctv/state.json").exists() and not (tmp_path / ".config/sentryzero/state.json").exists()
    assert any(l.startswith("Kept ") for l in lines)


def test_unresolvable_user_path_does_not_stop_the_other_moves(tmp_path):
    _cfg(tmp_path, '[recording]\nclips_dir = "~nosuchuser/x"\n')
    make(tmp_path / ".cache/zerocctv/model.onnx", "m")
    move_old_folders(tmp_path)
    assert (tmp_path / ".cache/sentryzero/model.onnx").exists()


def test_cross_filesystem_copy_that_fails_keeps_the_original_and_no_partial_file(tmp_path, monkeypatch):
    import errno
    make(tmp_path / ".cache/zerocctv/model.onnx", "model")
    make(tmp_path / ".cache/sentryzero/other", "x")
    real_replace = migrate.os.replace
    calls = []

    def replace(a, b):
        calls.append(1)
        if len(calls) == 1:
            raise OSError(errno.EXDEV, "cross-device")
        return real_replace(a, b)

    def half_copy(src, dst, **k):
        make(dst, "mod")
        raise OSError("disk full")
    monkeypatch.setattr(migrate.os, "replace", replace)
    monkeypatch.setattr(migrate.shutil, "copy2", half_copy)
    lines = move_old_folders(tmp_path)
    assert (tmp_path / ".cache/zerocctv/model.onnx").read_text() == "model"
    assert not (tmp_path / ".cache/sentryzero/model.onnx").exists()
    assert list((tmp_path / ".cache/sentryzero").glob("*.part")) == []
    assert lines[0].startswith("Couldn't")


def test_other_oserror_does_not_fall_back_to_a_copy(tmp_path, monkeypatch):
    make(tmp_path / ".config/zerocctv/state.json", "s")

    def deny(*a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(migrate.os, "replace", deny)
    monkeypatch.setattr(migrate.shutil, "copy2", lambda *a, **k: (_ for _ in ()).throw(AssertionError("copied")))
    assert move_old_folders(tmp_path)[0].startswith("Couldn't")


def test_empty_old_clips_parent_is_removed(tmp_path):
    (tmp_path / "zerocctv").mkdir()
    move_old_folders(tmp_path)
    assert not (tmp_path / "zerocctv").exists()


def test_config_named_state_stays_but_config_and_the_rest_move(tmp_path):
    from sentryzero.settings import load_settings
    old = tmp_path / ".config/zerocctv"
    _cfg(tmp_path, f'state_path = "{(old / "state.json").as_posix()}"\n')
    make(old / "state.json", "s")
    make(old / "ui.json", "u")
    lines = move_old_folders(tmp_path)
    new = tmp_path / ".config/sentryzero"
    assert (new / "config.toml").exists() and not (new / "ui.json").exists() and not (new / "state.json").exists()
    assert sorted(p.name for p in old.iterdir()) == ["state.json", "ui.json"]
    assert load_settings(new / "config.toml").state_path == Path(old / "state.json")
    assert any(l.startswith("Kept ") and l.endswith("state.json (named in config.toml)") for l in lines)
    move_old_folders(tmp_path)  # a second start changes nothing
    assert sorted(p.name for p in old.iterdir()) == ["state.json", "ui.json"]


def test_clips_dir_elsewhere_in_the_old_root_moves_clips_and_keeps_the_named_folder(tmp_path):
    named = tmp_path / "zerocctv/other"
    _cfg(tmp_path, f'[recording]\nclips_dir = "{named.as_posix()}"\n')
    make(named / "a.mp4", "n")
    make(tmp_path / "zerocctv/clips/b.mp4", "c")
    lines = move_old_folders(tmp_path)
    assert (tmp_path / "Videos/SentryZero/b.mp4").exists() and (named / "a.mp4").exists()
    assert not (tmp_path / "zerocctv/clips").exists()
    assert any(l == f"Kept {named} (named in config.toml)" for l in lines)
    assert not any("zerocctv/clips (named" in l.replace("\\", "/") for l in lines)


def test_no_clips_folder_but_a_named_path_in_the_old_root_is_reported(tmp_path):
    named = tmp_path / "zerocctv/other"
    _cfg(tmp_path, f'[recording]\nclips_dir = "{named.as_posix()}"\n')
    make(named / "a.mp4", "n")
    lines = move_old_folders(tmp_path)
    assert (named / "a.mp4").exists()
    assert f"Kept {named} (named in config.toml)" in lines


def test_kept_state_file_keeps_the_setup_choices_the_app_reads(tmp_path):
    from sentryzero.settings import load_settings
    from sentryzero.ui_settings import UiSettingsStore
    old = tmp_path / ".config/zerocctv"
    _cfg(tmp_path, f'state_path = "{(old / "state.json").as_posix()}"\n')
    make(old / "state.json", "{}")
    make(old / "ui.json", '{"storage_limit_mb": 4000, "sensitivity": "HIGH"}')
    move_old_folders(tmp_path)
    settings = load_settings(tmp_path / ".config/sentryzero/config.toml")
    ui = UiSettingsStore(settings.state_path.with_name("ui.json")).load()
    assert ui.storage_limit_mb == 4000 and ui.sensitivity == "HIGH"


def test_moved_is_logged_only_when_something_moved(tmp_path):
    old = tmp_path / ".config/zerocctv"
    _cfg(tmp_path, f'state_path = "{(old / "state.json").as_posix()}"\n')
    make(old / "state.json", "s")
    first = move_old_folders(tmp_path)
    assert any(l.startswith("Moved ") for l in first)  # config.toml moved
    second = move_old_folders(tmp_path)
    assert not any(l.startswith("Moved ") for l in second)
    assert any(l.startswith("Kept ") for l in second)


def test_config_file_given_on_the_command_line_names_paths_too(tmp_path):
    other = tmp_path / "elsewhere.toml"
    old = tmp_path / ".config/zerocctv"
    make(other, f'state_path = "{(old / "state.json").as_posix()}"\n')
    make(old / "state.json", "s")
    make(old / "ui.json", "u")
    lines = move_old_folders(tmp_path, config=other)
    assert (old / "state.json").exists() and (old / "ui.json").exists()
    assert not (tmp_path / ".config/sentryzero/state.json").exists()
    assert any(l.startswith("Kept ") for l in lines)


def test_cli_passes_the_config_option_to_the_move(tmp_path, monkeypatch):
    from sentryzero import cli
    from sentryzero.settings import SettingsError
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    seen = {}

    def spy(home, config=None):
        seen["config"] = config
        return []
    monkeypatch.setattr(cli, "move_old_folders", spy)
    monkeypatch.setattr(cli, "load_settings", lambda path: (_ for _ in ()).throw(SettingsError("stop")))
    cli.main(["--config", str(tmp_path / "x.toml"), "run"])
    assert seen["config"] == tmp_path / "x.toml"
