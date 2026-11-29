"""The Store package build (packaging/build_deb.py), with fakes for pip, the model, commands
and downloads, so it runs on any PC."""
import copy
import http.client
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from sentryzero.model_file import MODEL_FILE

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "packaging" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_deb = _load("build_deb")
deb_checks = _load("deb_checks")
check_desktop = _load("check_desktop")

LISTING = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
VERSION = re.search(r'__version__ = "([^"]+)"',
                    (ROOT / "src" / "sentryzero" / "__init__.py").read_text(encoding="utf-8")).group(1)
DEB = f"sentryzero_{VERSION}_arm64.deb"
STARTER = (b"#!/bin/sh\n"
           b"export PYTHONPATH=/usr/lib/sentryzero/vendor:/usr/lib/sentryzero/app\n"
           b"exec /usr/bin/python3 -P -s -m sentryzero app\n")
DESKTOP = (b"[Desktop Entry]\nName=SentryZero\nExec=/usr/share/APPLaunch/bin/sentryzero\n"
           b"Terminal=false\nIcon=share/images/sentryzero.png\nType=Application\n")
STORE_SCRIPT = b"# fake Store script\n"


FAKE_CV2 = ("__version__ = 'fake'\n"
            "class dnn:\n"
            "    @staticmethod\n"
            "    def readNet(path):\n"
            "        with open(path, 'rb') as fh:\n"
            "            assert fh.read(), 'the model file is empty'\n")


def fake_pip(target):
    target = Path(target)
    (target / "cv2").mkdir(parents=True)
    (target / "cv2" / "__init__.py").write_text(FAKE_CV2, encoding="utf-8")
    info = target / "opencv_python_headless-X.dist-info"
    info.mkdir()
    (info / "LICENSE.txt").write_text("the fake OpenCV licence\n", encoding="utf-8")
    (info / "METADATA").write_text("Name: opencv-python-headless\n", encoding="utf-8")


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "cache" / MODEL_FILE
    path.parent.mkdir()
    path.write_bytes(b"a small fake model")
    return path


def _stage(tmp_path, model, listing=LISTING, version=VERSION):
    stage = tmp_path / "stage"
    control = build_deb.stage(ROOT, stage, listing, version,
                              pip_install=fake_pip, get_model=lambda: model)
    return stage, control


@pytest.fixture
def staged(tmp_path, model):
    return _stage(tmp_path, model)


class Outside:
    """Fake subprocess run and HTTP fetch for build(); records every call."""

    def __init__(self, meta_errors="", meta_warnings="", bad_paths="", meta_exit=0,
                 registry=None, newer=True, fetch_fails=False, fetch_error=None,
                 dpkg_deb_error="", sneak_in=None, git_status="", git_missing=False):
        self.meta_errors, self.meta_warnings, self.bad_paths = meta_errors, meta_warnings, bad_paths
        self.meta_exit, self.registry, self.newer = meta_exit, registry, newer
        self.fetch_error = fetch_error or (OSError("no network") if fetch_fails else None)
        self.dpkg_deb_error = dpkg_deb_error
        self.sneak_in = sneak_in or {}  # {path: bytes} put into the stage at compile time
        self.git_status, self.git_missing = git_status, git_missing
        self.calls, self.fetched = [], []

    def run(self, cmd, **kwargs):
        cmd = [str(c) for c in cmd]
        self.calls.append((cmd, kwargs))
        code = 0
        if cmd[0] == "git":
            if self.git_missing:
                raise FileNotFoundError("git")
            out = "abc1234\n" if "rev-parse" in cmd else self.git_status
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        if "compileall" in cmd:
            stage = Path(cmd[-1]).parents[3]  # <stage>/usr/lib/sentryzero/app
            for rel, data in self.sneak_in.items():
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                (stage / rel).write_bytes(data)
        if cmd[0] == "dpkg-deb":
            if self.dpkg_deb_error:
                return SimpleNamespace(returncode=2, stdout="", stderr=self.dpkg_deb_error)
            Path(cmd[-1]).write_bytes(b"a fake .deb")
        elif cmd[0] == "dpkg":
            code = 0 if self.newer else 1
        elif self.script_args(cmd, "store_meta_policy.py") is not None:
            _pkg, _pkg_dir, _pool, errors, warnings, _help = self.script_args(cmd, "store_meta_policy.py")
            if self.meta_errors:
                Path(errors).write_text(self.meta_errors, encoding="utf-8")
            if self.meta_warnings:
                Path(warnings).write_text(self.meta_warnings, encoding="utf-8")
            code = self.meta_exit
        elif self.script_args(cmd, "install_path_policy.py") is not None:
            _pkg, _deb, bad, _help = self.script_args(cmd, "install_path_policy.py")
            if self.bad_paths:
                Path(bad).write_text(self.bad_paths, encoding="utf-8")
        return SimpleNamespace(returncode=code, stdout="", stderr="")

    @staticmethod
    def script_args(cmd, name):
        for i, part in enumerate(cmd):
            if part.endswith(name):
                return cmd[i + 1:]
        return None

    def commands(self):
        return [cmd for cmd, _ in self.calls]

    def call_of(self, name):
        return next((cmd, kw) for cmd, kw in self.calls if any(c.endswith(name) for c in cmd))

    def fetch(self, url):
        self.fetched.append(url)
        if self.fetch_error is not None:
            raise self.fetch_error
        if url == build_deb.REGISTRY_URL:
            return json.dumps(self.registry or {"apps": []}).encode("utf-8")
        return STORE_SCRIPT


def _build(tmp_path, model, outside, release=False, repo=ROOT):
    return build_deb.build(repo, tmp_path / "dist", release, pip_install=fake_pip,
                           get_model=lambda: model, run=outside.run, fetch=outside.fetch)


@pytest.fixture
def placeholder_maintainer(monkeypatch):
    # The real MAINTAINER is filled in; these tests are about the placeholder.
    monkeypatch.setattr(build_deb, "MAINTAINER", "MAINTAINER")


@pytest.fixture
def placeholder_repo(tmp_path):
    """A copy of the checkout whose app-builder.json has the placeholders put back."""
    repo = tmp_path / "placeholder-repo"
    repo.mkdir()
    shutil.copytree(ROOT / "src", repo / "src",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "store", repo / "store")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(ROOT / name, repo / name)
    listing = copy.deepcopy(LISTING)
    listing["description"] = "SUMMARY"
    listing["store"]["summary"] = "SUMMARY"
    listing["store"]["description"] = "DESCRIPTION"
    listing["store"]["author"]["display_name"] = "AUTHOR"
    (repo / "app-builder.json").write_text(json.dumps(listing), encoding="utf-8")
    return repo


# ---- stage() ----

def test_stage_writes_the_package_tree(staged, model):
    stage, _ = staged
    app = "usr/lib/sentryzero/app/sentryzero"
    for rel in (f"{app}/__init__.py", f"{app}/__main__.py", f"{app}/ui/icon.py",
                f"{app}/models/{MODEL_FILE}",
                "usr/lib/sentryzero/vendor/cv2/__init__.py",
                "usr/share/APPLaunch/bin/sentryzero",
                "usr/share/APPLaunch/applications/sentryzero.desktop",
                "usr/share/APPLaunch/share/images/sentryzero.png",
                "usr/share/doc/sentryzero/LICENSE",
                "usr/share/doc/sentryzero/THIRD_PARTY_NOTICES.md",
                "usr/share/doc/sentryzero/opencv-python-headless/LICENSE.txt",
                "DEBIAN/control"):
        assert (stage / rel).is_file(), rel
    assert (stage / app / "models" / MODEL_FILE).read_bytes() == model.read_bytes()
    docs = stage / "usr" / "share" / "doc" / "sentryzero"
    assert (docs / "opencv-python-headless" / "LICENSE.txt").read_text(encoding="utf-8") == (
        "the fake OpenCV licence\n")
    assert (docs / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert (docs / "THIRD_PARTY_NOTICES.md").read_bytes() == (
        ROOT / "THIRD_PARTY_NOTICES.md").read_bytes()
    assert (stage / "usr/share/APPLaunch/applications/sentryzero.desktop").read_bytes() == DESKTOP
    icon = Image.open(stage / "usr/share/APPLaunch/share/images/sentryzero.png")
    assert icon.size == (256, 256) and icon.mode == "RGBA"
    source = ROOT / "src" / "sentryzero"
    wanted = {p.relative_to(source).as_posix() for p in source.rglob("*.py")
              if "__pycache__" not in p.parts}
    copied = {p.relative_to(stage / app).as_posix() for p in (stage / app).rglob("*.py")}
    assert wanted <= copied
    assert not [p for p in stage.rglob("*") if p.name == "__pycache__" or p.suffix == ".pyc"]


def test_starter_uses_absolute_paths_only(staged):
    stage, _ = staged
    starter = stage / "usr" / "share" / "APPLaunch" / "bin" / "sentryzero"
    data = starter.read_bytes()
    assert data == STARTER
    text = data.decode("utf-8")
    assert "~" not in text and "$HOME" not in text and "\r" not in text
    for word in re.split(r"[\s=:]+", text):
        word = word.removeprefix("#!")
        if "/" in word:
            assert word.startswith("/"), word
    if os.name != "nt":
        assert stat.S_IMODE(starter.stat().st_mode) == 0o755


def test_launcher_entry_passes_the_checker(staged):
    stage, _ = staged
    assert check_desktop.check_root(stage) == []


def _installed_size(stage):
    total = sum(p.stat().st_size for p in stage.rglob("*")
                if p.is_file() and "DEBIAN" not in p.relative_to(stage).parts)
    return str(math.ceil(total / 1024))


def test_control_fields(tmp_path, model):
    # A placeholder summary adds no description line; the real one is tested below.
    listing = copy.deepcopy(LISTING)
    listing["store"]["summary"] = "SUMMARY"
    stage, control = _stage(tmp_path, model, listing)
    size = _installed_size(stage)
    assert control == {
        "Package": "sentryzero",
        "Version": VERSION,
        "Architecture": "arm64",
        "Maintainer": build_deb.MAINTAINER,
        "Installed-Size": size,
        "Depends": build_deb.DEPENDS,
        "Section": "APPLaunch",
        "Priority": "optional",
        "Description": "SentryZero security camera",
    }
    assert (stage / "DEBIAN" / "control").read_bytes().decode("utf-8") == (
        "Package: sentryzero\n"
        f"Version: {VERSION}\n"
        "Architecture: arm64\n"
        f"Maintainer: {build_deb.MAINTAINER}\n"
        f"Installed-Size: {size}\n"
        f"Depends: {build_deb.DEPENDS}\n"
        "Section: APPLaunch\n"
        "Priority: optional\n"
        "Description: SentryZero security camera\n")


def test_control_description_carries_a_real_summary(tmp_path, model):
    listing = copy.deepcopy(LISTING)
    listing["store"]["summary"] = "Security camera with motion detection and phone notifications"
    stage, control = _stage(tmp_path, model, listing)
    assert control["Description"] == (
        "SentryZero security camera\n"
        " Security camera with motion detection and phone notifications")
    text = (stage / "DEBIAN" / "control").read_text(encoding="utf-8")
    assert text.endswith("Description: SentryZero security camera\n"
                         " Security camera with motion detection and phone notifications\n")


def test_installed_size_counts_what_the_build_adds_after_staging(tmp_path, model):
    big = "usr/lib/sentryzero/app/sentryzero/__pycache__/big.cpython-313.pyc"
    assert _build(tmp_path, model, Outside(sneak_in={big: b"x" * 300_000})) == 0
    stage = tmp_path / "dist" / "stage"
    text = (stage / "DEBIAN" / "control").read_text(encoding="utf-8")
    assert f"Installed-Size: {_installed_size(stage)}\n" in text
    assert int(_installed_size(stage)) > 300_000 // 1024


def test_m5stack_in_the_summary_stays_in_the_description(tmp_path, model):
    listing = copy.deepcopy(LISTING)
    listing["store"]["summary"] = "Security camera for the M5Stack CardputerZero"
    _, control = _stage(tmp_path, model, listing)
    assert control["Description"].endswith("\n Security camera for the M5Stack CardputerZero")


def test_release_refuses_an_m5stack_maintainer(tmp_path, model, capsys, monkeypatch):
    monkeypatch.setattr(build_deb, "MAINTAINER", "M5Stack <someone@users.noreply.github.com>")
    assert _build(tmp_path, model, Outside(), release=True) == 1
    assert 'The placeholder "M5Stack" is still there.' in capsys.readouterr().out


def test_build_script_loads_without_opencv(tmp_path):
    code = ("import sys, importlib.util\n"
            "sys.modules['cv2'] = None  # any import of OpenCV fails\n"
            "spec = importlib.util.spec_from_file_location('build_deb', sys.argv[1])\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "print(module.model_file.MODEL_FILE)\n")
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(ROOT / "packaging" / "build_deb.py")],
        capture_output=True, text=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == MODEL_FILE


def test_english_half_keeps_the_names_after_the_colon(tmp_path):
    errors = tmp_path / "meta-errors.txt"
    errors.write_text(
        "icon file is missing or not a PNG / icon 文件缺失或不是 PNG：icon.png\n"
        "permissions has undefined keys / permissions 含未定义的键：gps, wifi"
        "（只允许上述 7 项 only the 7 keys above are allowed）\n"
        "share_code is required: exactly 4 letters/digits (e.g. LOFI) / share_code 必填：4 位字母"
        "或数字，用户可在商店里用它快速找到应用\n"
        "screenshots is required: 1-6 PNGs at 320×170 / screenshots 必填：至少 1 张、最多 6 张 "
        "320×170 的 PNG 截图\n"
        "the .deb Maintainer is still a template placeholder (M5Stack): set your own name / "
        "deb 的 Maintainer 还是模板占位值（M5Stack）：请在 cmake/cm0-package.cmake 里改\n"
        "a line with no Chinese half\n", encoding="utf-8")
    assert build_deb._lines(errors) == [
        "Store check: icon file is missing or not a PNG: icon.png",
        "Store check: permissions has undefined keys: gps, wifi",
        "Store check: share_code is required: exactly 4 letters/digits (e.g. LOFI)",
        "Store check: screenshots is required: 1-6 PNGs at 320×170",
        "Store check: the .deb Maintainer is still a template placeholder (M5Stack): "
        "set your own name",
        "Store check: a line with no Chinese half",
    ]


def test_depends_lists_what_the_device_code_imports():
    names = [part.split("(")[0].strip()
             for alt in build_deb.DEPENDS.split(",") for part in alt.split("|")]
    for name in ("python3", "python3-numpy", "python3-pil", "python3-requests",
                 "python3-picamera2", "python3-libcamera", "python3-av", "python3-evdev",
                 "fonts-dejavu-mono"):
        assert name in names
    assert not any("opencv" in n for n in names)  # OpenCV is bundled, not the 62-package apt one


def test_opencv_is_pinned():
    assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", build_deb.OPENCV_VERSION)


def test_staged_tree_passes_package_checks(staged):
    stage, control = staged
    assert deb_checks.package_problems(stage, control) == []


@pytest.mark.skipif(os.name == "nt", reason="needs Unix file modes")
def test_stage_sets_the_modes(staged):
    stage, _ = staged
    starter = stage / "usr" / "share" / "APPLaunch" / "bin" / "sentryzero"
    for path in [stage, *stage.rglob("*")]:
        mode = stat.S_IMODE(path.stat().st_mode)
        if path.is_dir() or path == starter:
            assert mode == 0o755, path
        else:
            assert mode == 0o644, path


def test_version_mismatch_stops_the_build(tmp_path, model):
    listing = copy.deepcopy(LISTING)
    listing["version"] = "0.5.9"
    with pytest.raises(build_deb.BuildError, match=r"0\.5\.9"):
        _stage(tmp_path, model, listing)
    assert not (tmp_path / "stage").exists()
    with pytest.raises(build_deb.BuildError, match=r"0\.0\.1"):
        _stage(tmp_path, model, version="0.0.1")


def test_build_stops_before_building_on_a_version_mismatch(tmp_path, model, capsys):
    repo = tmp_path / "repo"
    (repo / "src" / "sentryzero").mkdir(parents=True)
    (repo / "src" / "sentryzero" / "__init__.py").write_text(
        f'__version__ = "{VERSION}"\n', encoding="utf-8")
    listing = copy.deepcopy(LISTING)
    listing["version"] = "0.5.9"
    (repo / "app-builder.json").write_text(json.dumps(listing), encoding="utf-8")
    outside = Outside()
    assert _build(tmp_path, model, outside, repo=repo) == 1
    out = capsys.readouterr().out
    assert "0.5.9" in out and VERSION in out
    assert [cmd for cmd in outside.commands() if cmd[0] != "git"] == []  # nothing was built


# ---- build() ----

def test_release_build_refuses_placeholders(tmp_path, model, capsys, placeholder_maintainer,
                                            placeholder_repo):
    assert _build(tmp_path, model, Outside(), release=True, repo=placeholder_repo) == 1
    out = capsys.readouterr().out
    for word in ("AUTHOR", "MAINTAINER", "SUMMARY", "DESCRIPTION"):
        assert f'The placeholder "{word}" is still there.' in out
    assert "TEST BUILD" not in out


def test_test_build_allows_placeholders(tmp_path, model, capsys, placeholder_maintainer,
                                        placeholder_repo):
    assert _build(tmp_path, model, Outside(), release=False, repo=placeholder_repo) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("TEST BUILD: placeholders allowed")
    for word in ("AUTHOR", "MAINTAINER", "SUMMARY", "DESCRIPTION"):
        assert f'The placeholder "{word}" is still there.' in out  # listed, but allowed
    assert (tmp_path / "dist" / DEB).is_file()
    assert DEB in out and "MB" in out
    assert "Largest file: usr/" in out


def test_release_build_with_the_real_files_passes_with_no_problems(tmp_path, model, capsys):
    assert _build(tmp_path, model, Outside(), release=True) == 0
    out = capsys.readouterr().out
    assert "The placeholder" not in out
    assert "TEST BUILD: placeholders allowed" not in out
    assert "Screenshots:" not in out
    assert "Problems:" not in out
    assert (tmp_path / "dist" / DEB).is_file()


def test_build_compiles_the_app_and_builds_the_deb_as_root_owned(tmp_path, model):
    outside = Outside()
    _build(tmp_path, model, outside)
    stage = tmp_path / "dist" / "stage"
    commands = outside.commands()
    compile_cmd = next(c for c in commands if "compileall" in c)
    assert compile_cmd[:4] == [build_deb.DEVICE_PYTHON, "-m", "compileall", "-q"]
    assert compile_cmd[-1] == str(stage / "usr" / "lib" / "sentryzero" / "app")
    assert ["dpkg-deb", "--root-owner-group", "--build", str(stage),
            str(tmp_path / "dist" / DEB)] in commands
    assert commands.index(compile_cmd) < commands.index(
        next(c for c in commands if c[0] == "dpkg-deb"))


def _load_check_args(stage):
    model = stage / "usr" / "lib" / "sentryzero" / "app" / "sentryzero" / "models" / MODEL_FILE
    return [build_deb.DEVICE_PYTHON, "-P", "-s", "-B", "-c", build_deb.LOAD_CHECK,
            str(stage), str(model)]


def _load_check_path(stage):
    lib = stage / "usr" / "lib" / "sentryzero"
    return os.pathsep.join([str(lib / "vendor"), str(lib / "app")])


def test_load_check_runs_like_the_starter(tmp_path, model):
    outside = Outside()
    _build(tmp_path, model, outside)
    stage = tmp_path / "dist" / "stage"
    cmd, kwargs = next((c, k) for c, k in outside.calls if build_deb.LOAD_CHECK in c)
    assert cmd == _load_check_args(stage)
    assert kwargs["cwd"] == "/"
    assert kwargs["env"]["PYTHONPATH"] == _load_check_path(stage)
    for text in ("import cv2", "sentryzero.cli", "cv2.dnn.readNet(model)",
                 "/usr/lib/python3/dist-packages", "WARNING: "):
        assert text in build_deb.LOAD_CHECK
    commands = outside.commands()
    assert commands.index(cmd) < commands.index(next(c for c in commands if c[0] == "dpkg-deb"))


def _run_load_check(stage):
    # The check script itself, run for real with this PC's Python against a staged tree
    # (fake OpenCV in vendor/, the real app copy, this venv's numpy).
    cmd = [sys.executable] + _load_check_args(stage)[1:]
    return subprocess.run(cmd, env={**os.environ, "PYTHONPATH": _load_check_path(stage)},
                          cwd="/", capture_output=True, text=True)


def test_load_check_passes_on_a_good_stage(staged):
    stage, _ = staged
    result = _run_load_check(stage)
    assert result.returncode == 0, result.stderr
    assert "load from the package" in result.stdout
    # The check runs this same Python, so it sees the same numpy this test imports. Only a numpy
    # outside the system's python3-numpy folder gets the warning (a PC has one, the device does not).
    import numpy
    numpy_dir = os.path.dirname(os.path.realpath(numpy.__file__))
    warned = "WARNING: numpy is not the system's python3-numpy" in result.stdout
    if numpy_dir.startswith("/usr/lib/python3/dist-packages" + os.sep):
        assert not warned, result.stdout
    else:
        assert warned, result.stdout


def test_load_check_fails_when_opencv_is_not_the_bundled_one(staged):
    stage, _ = staged
    shutil.rmtree(stage / "usr" / "lib" / "sentryzero" / "vendor" / "cv2")
    result = _run_load_check(stage)
    assert result.returncode != 0
    assert "OpenCV loaded from" in result.stderr and "not from the package" in result.stderr


def test_load_check_fails_when_the_model_does_not_load(staged):
    stage, _ = staged
    (stage / "usr" / "lib" / "sentryzero" / "app" / "sentryzero" / "models" / MODEL_FILE
     ).write_bytes(b"")
    result = _run_load_check(stage)
    assert result.returncode != 0 and "the model file is empty" in result.stderr


def test_load_check_warning_reaches_the_summary(tmp_path, model, capsys):
    class NumpyElsewhere(Outside):
        def run(self, cmd, **kwargs):
            result = super().run(cmd, **kwargs)
            if build_deb.LOAD_CHECK in cmd:
                result.stdout = "numpy 2.2 from /somewhere\nWARNING: numpy is not the system's\n"
            return result

    assert _build(tmp_path, model, NumpyElsewhere()) == 0
    out = capsys.readouterr().out
    summary = out[out.index("Warnings (not blocking):"):]
    assert "numpy is not the system's" in summary


def test_pip_keeps_its_temporary_files_under_dist(tmp_path):
    tmp = tmp_path / "dist" / "tmp"
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(cmd=cmd, kwargs=kwargs, tmp_was_there=tmp.is_dir())
        return SimpleNamespace(returncode=0)

    build_deb.pip_installer(tmp, run=fake_run)(tmp_path / "vendor")
    assert seen["kwargs"]["env"]["TMPDIR"] == str(tmp)
    assert seen["kwargs"]["env"]["PIP_CONFIG_FILE"] == os.devnull  # no pip.conf at all
    assert "--isolated" in seen["cmd"]  # no PIP_* variables, no user config
    assert seen["kwargs"]["check"] is True
    assert seen["tmp_was_there"] and not tmp.exists()
    cmd = seen["cmd"]
    assert cmd[cmd.index("--target") + 1] == str(tmp_path / "vendor")
    assert cmd[-1] == f"opencv-python-headless=={build_deb.OPENCV_VERSION}"


def test_pip_temporary_folder_goes_even_when_pip_fails(tmp_path):
    tmp = tmp_path / "dist" / "tmp"

    def failing_run(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd)

    with pytest.raises(subprocess.CalledProcessError):
        build_deb.pip_installer(tmp, run=failing_run)(tmp_path / "vendor")
    assert not tmp.exists()


def test_main_puts_pip_temporary_files_under_the_output_folder(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(build_deb, "build",
                        lambda repo, dist, release, **helpers: seen.update(helpers) or 0)
    monkeypatch.setattr(build_deb.os, "geteuid", lambda: 1000, raising=False)
    assert build_deb.main(["--out", str(tmp_path / "out")]) == 0
    runs = []
    monkeypatch.setattr(build_deb.subprocess, "run",
                        lambda cmd, **kwargs: runs.append(kwargs) or SimpleNamespace(returncode=0))
    seen["pip_install"](tmp_path / "vendor")
    assert runs[0]["env"]["TMPDIR"] == str(tmp_path / "out" / "tmp")


def test_build_cleans_the_old_stage(tmp_path, model):
    old = tmp_path / "dist" / "stage" / "usr" / "local" / "old.txt"
    old.parent.mkdir(parents=True)
    old.write_text("left over", encoding="utf-8")
    assert _build(tmp_path, model, Outside()) == 0
    assert not old.exists()


def test_store_scripts_come_from_the_pinned_commit(tmp_path, model):
    outside = Outside()
    _build(tmp_path, model, outside)
    assert re.fullmatch(r"[0-9a-f]{40}", build_deb.STORE_CHECKS_COMMIT)
    checks = tmp_path / "dist" / "store-checks"
    for name in ("install_path_policy.py", "store_meta_policy.py"):
        url = ("https://raw.githubusercontent.com/CardputerZero/packages/"
               f"{build_deb.STORE_CHECKS_COMMIT}/.github/scripts/{name}")
        assert url in outside.fetched
        assert (checks / name).read_bytes() == STORE_SCRIPT
    assert build_deb.REGISTRY_URL not in outside.fetched  # only a release build reads it


def test_store_scripts_run_like_the_store_runs_them(tmp_path, model):
    outside = Outside()
    _build(tmp_path, model, outside)
    checks = tmp_path / "dist" / "store-checks"
    cmd, kwargs = outside.call_of("store_meta_policy.py")
    pkg_dir = checks / "pool" / "sentryzero"
    assert Outside.script_args(cmd, "store_meta_policy.py")[:3] == [
        "sentryzero", str(pkg_dir), str(checks / "pool")]
    assert kwargs["env"]["DEB_MAINTAINER"] == build_deb.MAINTAINER
    cmd, _ = outside.call_of("install_path_policy.py")
    assert Outside.script_args(cmd, "install_path_policy.py")[:2] == [
        "sentryzero", str(tmp_path / "dist" / DEB)]


def test_store_meta_is_staged_like_the_store_keeps_it(tmp_path, model):
    _build(tmp_path, model, Outside())
    pool = tmp_path / "dist" / "store-checks" / "pool"
    assert [p.name for p in pool.iterdir()] == ["sentryzero"]
    meta = json.loads((pool / "sentryzero" / "meta.json").read_text(encoding="utf-8"))
    assert meta["title"] == "SentryZero"
    assert meta["icon"] == "icon.png"
    assert deb_checks.png_size(pool / "sentryzero" / "icon.png") == (256, 256)
    for key in ("summary", "description", "categories", "license", "source_repo", "author",
                "share_code", "permissions"):
        assert meta[key] == LISTING["store"][key]
    names = ["1-menu.png", "2-test-camera.png", "3-start-watch.png", "4-setup.png",
             "5-recorded.png"]
    assert meta["screenshots"] == [f"screenshots/{n}" for n in names]
    for n in names:
        assert deb_checks.png_size(pool / "sentryzero" / "screenshots" / n) == (320, 170)


def test_store_meta_copies_screenshots_into_a_screenshots_folder(tmp_path):
    base = tmp_path / "repo"
    for rel, size in (("store/icon.png", (256, 256)), ("store/shots/1-menu.png", (320, 170)),
                      ("other/2-watch.png", (320, 170))):
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", size).save(base / rel)
    listing = copy.deepcopy(LISTING)
    listing["store"]["screenshots"] = ["store/shots/1-menu.png", "other/2-watch.png"]
    pkg_dir = build_deb.stage_meta(listing, base, tmp_path / "pool" / "sentryzero")
    meta = json.loads((pkg_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["screenshots"] == ["screenshots/1-menu.png", "screenshots/2-watch.png"]
    for rel in meta["screenshots"]:
        assert deb_checks.png_size(pkg_dir / rel) == (320, 170)


def test_store_path_problem_fails_a_test_build(tmp_path, model, capsys):
    outside = Outside(bad_paths="usr/games/x — not an allowed install location / "
                                "不在允许的安装位置内\n")
    assert _build(tmp_path, model, outside) == 1
    out = capsys.readouterr().out
    assert "usr/games/x — not an allowed install location" in out
    assert "不在" not in out  # the English half only
    assert "TEST BUILD: placeholders allowed" not in out


def test_store_maintainer_complaint_is_a_placeholder(tmp_path, model, capsys):
    complaint = ("the .deb Maintainer is still a template placeholder (TODO <a@example.com>): set "
                 "your own name/email / deb 的 Maintainer 还是模板占位值\n")
    assert _build(tmp_path, model, Outside(meta_errors=complaint)) == 0
    assert "the .deb Maintainer is still a template placeholder" in capsys.readouterr().out
    assert _build(tmp_path, model, Outside(meta_errors=complaint), release=True) == 1


def test_store_warnings_are_shown_but_do_not_block(tmp_path, model, capsys):
    outside = Outside(meta_warnings="consider adding locales (localized title/summary) / "
                                    "建议提供 locales\n")
    assert _build(tmp_path, model, outside) == 0
    out = capsys.readouterr().out
    assert "consider adding locales (localized title/summary)" in out


def test_store_script_that_crashes_is_a_problem(tmp_path, model, capsys):
    assert _build(tmp_path, model, Outside(meta_exit=1)) == 1
    assert "store_meta_policy.py" in capsys.readouterr().out


def test_store_errors_other_than_placeholders_fail_a_test_build(tmp_path, model):
    outside = Outside(meta_errors="share_code 'TEMP' is a template placeholder / 分享码\n")
    assert _build(tmp_path, model, outside) == 1


def test_maintainer_script_fails_a_test_build(tmp_path, model, capsys):
    assert _build(tmp_path, model, Outside(sneak_in={"DEBIAN/postinst": b"#!/bin/sh\n"})) == 1
    out = capsys.readouterr().out
    assert "DEBIAN/postinst is not allowed: the package has no maintainer scripts." in out
    assert "TEST BUILD: placeholders allowed" not in out


def test_failed_dpkg_deb_fails_a_test_build(tmp_path, model, capsys):
    error = "dpkg-deb: error: maintainer script 'postinst' has bad permissions 644"
    outside = Outside(dpkg_deb_error=error)
    assert _build(tmp_path, model, outside) == 1
    out = capsys.readouterr().out
    assert error in out
    assert f"No .deb was built ({DEB})." in out
    assert "TEST BUILD: placeholders allowed" not in out
    assert not any(part.endswith("install_path_policy.py")
                   for cmd in outside.commands() for part in cmd)


def test_missing_author_is_not_a_placeholder(tmp_path, model, capsys):
    outside = Outside(meta_errors="author.display_name is required — the store renders it in "
                                  "lists and detail pages / author.display_name（作者显示名）必填\n")
    assert _build(tmp_path, model, outside) == 1
    assert "Store check: author.display_name is required" in capsys.readouterr().out


ALLOWED_IN_A_TEST_BUILD = [
    *[f'The placeholder "{p}" is still there.' for p in deb_checks.PLACEHOLDERS],
    "Screenshots: need 1 to 6, found 0.",
    "Store check: screenshots is required: 1-6 PNGs at 320×170",
    "Store check: the .deb Maintainer is still a template placeholder (TODO <a@example.com>): "
    "set your own name/email in APP_MAINTAINER in cmake/cm0-package.cmake and rebuild",
    "Store check: author.display_name is still a template placeholder ('TODO') — use your own name",
    "Store check: author.email is still a template placeholder (a@example.com) — use your own "
    "email or drop the field",
]
BLOCKED_IN_A_TEST_BUILD = [
    "DEBIAN/postinst is not allowed: the package has no maintainer scripts.",
    "Building the .deb (dpkg-deb) failed (exit 2): dpkg-deb: error: maintainer script 'postinst' "
    "has bad permissions 644",
    f"No .deb was built ({DEB}).",
    "Store check: author.display_name is required — the store renders it in lists and detail pages",
    "usr/share/doc/sentryzero/AUTHORS is world-writable.",
    "usr/lib/sentryzero/app/DESCRIPTION is over 50 MB.",
    "usr/lib/sentryzero/OWNER.so is a program for the wrong processor (e_machine 62); "
    "it must be aarch64 (183).",
    "Store check: usr/lib/TODO/x — the directory name usr/lib/TODO/ must relate to the package "
    "name sentryzero",
    'The placeholder "SUMMARY" is still there. Something else too.',
    'The placeholder "SOMETHING" is still there.',
    "Store check: screenshot screenshots/1.png must be 320×170, got 640×340",
    "Store check: summary must be at most 80 characters (currently 81)",
    "Store check: share_code 'TEMP' is a template placeholder — pick your own 4-char code",
]


@pytest.mark.parametrize("problem", ALLOWED_IN_A_TEST_BUILD)
def test_test_build_allows_placeholders_and_no_screenshots(problem):
    assert build_deb.allowed_in_test_build(problem)


@pytest.mark.parametrize("problem", BLOCKED_IN_A_TEST_BUILD)
def test_test_build_blocks_everything_else(problem):
    assert not build_deb.allowed_in_test_build(problem)


def test_store_no_screenshots_line_is_recognised(tmp_path):
    errors = tmp_path / "meta-errors.txt"
    errors.write_text("screenshots is required: 1-6 PNGs at 320×170 / screenshots 必填：至少 1 张、"
                      "最多 6 张 320×170 的 PNG 截图\n", encoding="utf-8")
    [problem] = build_deb._lines(errors)
    assert build_deb.allowed_in_test_build(problem)


def test_download_failure_is_a_warning_in_a_test_build(tmp_path, model, capsys):
    assert _build(tmp_path, model, Outside(fetch_fails=True)) == 0
    out = capsys.readouterr().out
    assert "Couldn't download" in out
    assert out.rstrip().endswith("TEST BUILD: placeholders allowed")


def test_download_failure_fails_a_release_build(tmp_path, model, capsys, monkeypatch):
    monkeypatch.setattr(build_deb, "MAINTAINER", "Someone <someone@users.noreply.github.com>")
    assert _build(tmp_path, model, Outside(fetch_fails=True), release=True) == 1
    out = capsys.readouterr().out
    assert "Couldn't download" in out
    assert "registry" in out


def test_broken_download_is_handled_like_a_failed_one(tmp_path, model, capsys):
    error = http.client.IncompleteRead(b"part")
    assert _build(tmp_path, model, Outside(fetch_error=error)) == 0
    assert "Couldn't download the Store's" in capsys.readouterr().out
    assert _build(tmp_path, model, Outside(fetch_error=error), release=True) == 1
    out = capsys.readouterr().out
    assert "Couldn't download the Store's" in out and "Couldn't download the Store registry" in out


GIT_PATHS = ["src", "app-builder.json", "store", "LICENSE", "THIRD_PARTY_NOTICES.md", "packaging"]


def test_build_names_the_commit_and_checks_the_checkout(tmp_path, model, capsys):
    outside = Outside()
    assert _build(tmp_path, model, outside) == 0
    assert "Commit: abc1234" in capsys.readouterr().out
    commands = outside.commands()
    assert ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"] in commands
    assert ["git", "-C", str(ROOT), "status", "--porcelain", "--", *GIT_PATHS] in commands


def test_uncommitted_changes_are_a_warning_in_a_test_build(tmp_path, model, capsys):
    outside = Outside(git_status=" M src/sentryzero/cli.py\n?? packaging/extra.py\n")
    assert _build(tmp_path, model, outside) == 0
    out = capsys.readouterr().out
    summary = out[out.index("Warnings (not blocking):"):]
    assert "changes that are not committed" in summary
    assert "src/sentryzero/cli.py" in summary and "packaging/extra.py" in summary


def test_uncommitted_changes_are_a_problem_in_a_release_build(tmp_path, model, capsys):
    outside = Outside(git_status=" M src/sentryzero/cli.py\n")
    assert _build(tmp_path, model, outside, release=True) == 1
    out = capsys.readouterr().out
    problems = out[out.index("Problems:"):]
    assert "changes that are not committed" in problems and "src/sentryzero/cli.py" in problems


def test_no_git_is_only_a_warning(tmp_path, model, capsys, monkeypatch):
    assert _build(tmp_path, model, Outside(git_missing=True)) == 0
    out = capsys.readouterr().out
    assert "Couldn't check the checkout with git" in out[out.index("Warnings (not blocking):"):]
    monkeypatch.setattr(build_deb, "MAINTAINER", "Someone <someone@users.noreply.github.com>")
    # a real problem makes the "Problems:" section appear, so we can prove git is not in it
    bad = "usr/games/x — not an allowed install location / 不在允许的安装位置内\n"
    assert _build(tmp_path, model, Outside(git_missing=True, bad_paths=bad), release=True) == 1
    out = capsys.readouterr().out
    assert "Couldn't check the checkout with git" in out[out.index("Warnings (not blocking):"):]
    assert "not an allowed install location" in out[out.index("Problems:"):]
    assert "git" not in out[out.index("Problems:"):]
    # and with no other problem, a missing git alone still lets the release through
    assert _build(tmp_path, model, Outside(git_missing=True), release=True) == 0
    assert "Problems:" not in capsys.readouterr().out


def test_title_with_a_space_still_clashes():
    registry = {"apps": [{"title": "Sentry Zero", "share_code": "ABCD", "version": "1.0",
                          "download": {"package": "lookalike"}}]}
    assert build_deb.registry_problems(registry, LISTING, VERSION, Outside().run) == [
        'The title "SentryZero" is already used by lookalike.']


def test_release_build_checks_the_store_registry(tmp_path, model, capsys):
    registry = {"apps": [
        {"title": " sentryzero ", "share_code": "ABCD", "version": "1.0",
         "download": {"package": "someone-else"}},
        {"title": "Other", "share_code": "sntr", "version": "1.0",
         "download": {"package": "another"}},
        {"title": "SentryZero", "share_code": "SNTR", "version": VERSION,
         "download": {"package": "sentryzero"}},
    ]}
    outside = Outside(registry=registry, newer=False)
    assert _build(tmp_path, model, outside, release=True) == 1
    out = capsys.readouterr().out
    assert build_deb.REGISTRY_URL in outside.fetched
    assert 'The title "SentryZero" is already used by someone-else.' in out
    assert "The share code SNTR is already used by another." in out
    assert f"Version {VERSION} is not newer than the published {VERSION}." in out
    assert ["dpkg", "--compare-versions", VERSION, "gt", VERSION] in outside.commands()


def test_registry_with_an_older_own_version_is_fine():
    registry = {"apps": [{"title": "SentryZero", "share_code": "SNTR", "version": "0.5.0",
                          "download": {"package": "sentryzero"}}]}
    outside = Outside(newer=True)
    assert build_deb.registry_problems(registry, LISTING, VERSION, outside.run) == []
    assert outside.commands() == [["dpkg", "--compare-versions", VERSION, "gt", "0.5.0"]]


def test_listing_package_name_must_match_the_control():
    control = {"Package": "sentryzero"}
    assert build_deb.identity_problems(LISTING, control) == []
    listing = {**LISTING, "package_name": "sentry-zero"}
    assert build_deb.identity_problems(listing, control) == [
        'app-builder.json has package_name "sentry-zero"; the package is "sentryzero".']


# ---- the command line ----

def test_main_builds_into_dist_in_the_checkout(monkeypatch):
    seen = {}

    def fake_build(repo, dist, release, **helpers):
        seen.update(repo=repo, dist=dist, release=release, helpers=set(helpers))
        return 0

    monkeypatch.setattr(build_deb, "build", fake_build)
    monkeypatch.setattr(build_deb.os, "geteuid", lambda: 1000, raising=False)
    assert build_deb.main([]) == 0
    assert seen == {"repo": ROOT, "dist": ROOT / "dist", "release": False,
                    "helpers": {"pip_install", "get_model", "run", "fetch"}}
    assert build_deb.main(["--release", "--out", "elsewhere"]) == 0
    assert seen["dist"] == Path("elsewhere") and seen["release"] is True


def test_main_refuses_to_run_with_sudo(monkeypatch, capsys):
    monkeypatch.setattr(build_deb, "build", lambda *a, **k: pytest.fail("built as root"))
    monkeypatch.setattr(build_deb.os, "geteuid", lambda: 0, raising=False)
    assert build_deb.main([]) == 1
    assert "sudo" in capsys.readouterr().out


def test_build_deb_sh_starts_the_python_script():
    lines = (ROOT / "packaging" / "build-deb.sh").read_bytes().decode("utf-8").split("\n")
    assert lines[0] == "#!/bin/sh"
    assert 'exec python3 "$(dirname "$0")/build_deb.py" "$@"' in lines
