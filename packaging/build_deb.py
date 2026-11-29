#!/usr/bin/env python3
"""Build the CardputerZero Store package (.deb) on the CardputerZero and run every check.

    sh packaging/build-deb.sh              a test build: placeholders allowed
    sh packaging/build-deb.sh --release    the release build: any problem stops it
    sh packaging/build-deb.sh --out DIST   write somewhere other than dist/ in the checkout

It writes DIST/sentryzero_<version>_arm64.deb. It never needs sudo, and writes nothing outside
DIST except the person model cache (~/.cache/sentryzero/). Standard library, plus the app's own
modules (sentryzero.model_file, sentryzero.ui.icon) from the checkout's src. It needs no
system-wide OpenCV: only the bundled one is loaded, in a check run like the launcher runs the app.
"""
from __future__ import annotations

# ---- The owner fills this in when publishing ---------------------------------------------
# The .deb's Maintainer field: your "Name <email>". A release build refuses the placeholder.
MAINTAINER = "konstantine-ivanov <konstantine.dm@gmail.com>"
# -------------------------------------------------------------------------------------------

import argparse
import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable

if __name__ == "__main__":
    sys.dont_write_bytecode = True  # no __pycache__ in the checkout: only dist/ is written

REPO = Path(__file__).resolve().parent.parent
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from sentryzero import model_file  # noqa: E402  (no OpenCV import, unlike sentryzero.person)
from sentryzero.ui.icon import render_icon  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "deb_checks", Path(__file__).resolve().parent / "deb_checks.py")
deb_checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deb_checks)

PACKAGE = "sentryzero"
# The newest opencv-python-headless with an aarch64 abi3 wheel. It needs numpy >= 2, which the
# CardputerZero's apt python3-numpy (2.2, Debian 13) is. Every build checks that it loads.
OPENCV_VERSION = "5.1.0.95"
# What the device code imports, directly or through picamera2 (av for PyavOutput), and the
# DejaVu Sans Mono font file the screen uses (in fonts-dejavu-mono since Debian 13).
DEPENDS = ("python3 (>= 3.11), python3-numpy (>= 1:2.0), python3-pil, python3-requests, "
           "python3-picamera2, python3-libcamera, python3-av, python3-evdev, "
           "fonts-dejavu-mono | fonts-dejavu-core")
DESCRIPTION = "SentryZero security camera"

APP_DIR = "usr/lib/sentryzero/app"
VENDOR_DIR = "usr/lib/sentryzero/vendor"
STARTER_PATH = "usr/share/APPLaunch/bin/sentryzero"
# -P: the launcher's working folder (the user's home) never goes first on sys.path, so nothing
# there can shadow the packaged code. -s: the user's own site-packages are ignored.
STARTER = ("#!/bin/sh\n"
           "export PYTHONPATH=/usr/lib/sentryzero/vendor:/usr/lib/sentryzero/app\n"
           "exec /usr/bin/python3 -P -s -m sentryzero app\n")
DESKTOP_PATH = "usr/share/APPLaunch/applications/sentryzero.desktop"
DESKTOP = ("[Desktop Entry]\n"
           "Name=SentryZero\n"
           "Exec=/usr/share/APPLaunch/bin/sentryzero\n"
           "Terminal=false\n"
           "Icon=share/images/sentryzero.png\n"
           "Type=Application\n")
ICON_PATH = "usr/share/APPLaunch/share/images/sentryzero.png"
DOC_DIR = "usr/share/doc/sentryzero"
LICENCE_NAMES = ("LICENSE", "LICENCE", "COPYING", "NOTICE")

# The Store's own two checks, from CardputerZero/packages (main on 2026-11-29, read that day).
# That repo has no licence, so they are downloaded into DIST/store-checks/ and never committed.
STORE_CHECKS_COMMIT = "b43bd9823d743b7a08da98e8d9a6b053d0f1eb6c"
STORE_SCRIPT_URL = ("https://raw.githubusercontent.com/CardputerZero/packages/"
                    "{commit}/.github/scripts/{name}")
STORE_SCRIPTS = ("install_path_policy.py", "store_meta_policy.py")
REGISTRY_URL = ("https://raw.githubusercontent.com/CardputerZero/cardputerzero.github.io/"
                "main/generated/registry.json")
FETCH_ERRORS = (OSError, ValueError, http.client.HTTPException)  # e.g. IncompleteRead
# What goes into the package or decides the listing: a release is built only from these as
# committed.
CHECKOUT_PATHS = ("src", "app-builder.json", "store", "LICENSE", "THIRD_PARTY_NOTICES.md",
                  "packaging")

DEVICE_PYTHON = "/usr/bin/python3"  # what the starter runs
# Run on the staged tree the way the starter runs the app (-P -s, PYTHONPATH vendor:app, from /):
# OpenCV and the app must load from the package, and the bundled model must load in OpenCV.
# argv: <stage> <staged model>.
LOAD_CHECK = """\
import os, sys
stage, model = (os.path.realpath(p) for p in sys.argv[1:3])
import cv2, numpy, sentryzero.cli
for name, module in (("OpenCV", cv2), ("SentryZero", sentryzero.cli)):
    where = os.path.realpath(module.__file__)
    if not where.startswith(stage + os.sep):
        sys.exit(name + " loaded from " + where + ", not from the package")
cv2.dnn.readNet(model)
numpy_dir = os.path.dirname(os.path.realpath(numpy.__file__))
print("OpenCV", cv2.__version__, "and SentryZero load from the package, and so does the model.")
print("numpy", numpy.__version__, "from", numpy_dir)
if not numpy_dir.startswith("/usr/lib/python3/dist-packages" + os.sep):
    print("WARNING: numpy is not the system's python3-numpy (/usr/lib/python3/dist-packages), "
          "which is the one the package depends on.")
"""


class BuildError(Exception):
    """Something that stops the build before there is a package to check."""


# ---- staging the package tree ----

def app_version(repo: Path) -> str:
    text = (Path(repo) / "src" / "sentryzero" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", text, re.M)
    if not match:
        raise BuildError("src/sentryzero/__init__.py has no __version__.")
    return match.group(1)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))  # always \n line ends, also on Windows


def _vendor_licences(vendor: Path):
    """(file, path inside its .dist-info) for every licence file of the bundled packages."""
    for info in sorted(vendor.glob("*.dist-info")):
        for path in sorted(info.rglob("*")):
            if path.is_file() and path.name.upper().startswith(LICENCE_NAMES):
                yield path, path.relative_to(info)


def set_modes(root: Path) -> None:
    """Folders 0755, files 0644, the starter 0755 (where the platform has Unix modes)."""
    if os.name == "nt":
        return
    root = Path(root)
    for dirpath, _dirnames, filenames in os.walk(root):
        os.chmod(dirpath, 0o755)
        for name in filenames:
            path = Path(dirpath) / name
            if not path.is_symlink():
                os.chmod(path, 0o644)
    starter = root / STARTER_PATH
    if starter.is_file():
        os.chmod(starter, 0o755)


def stage(repo: Path, stage_dir: Path, listing: dict, version: str, *,
          pip_install: Callable[[Path], None], get_model: Callable[[], Path]) -> dict:
    """Lay out the package tree in stage_dir and return the control fields."""
    repo, stage_dir = Path(repo), Path(stage_dir)
    in_source = app_version(repo)
    in_listing = listing.get("version")
    if not version == in_source == in_listing:
        raise BuildError(
            f"The versions don't match: building {version}, src/sentryzero/__init__.py says "
            f"{in_source}, app-builder.json says {in_listing}. Make all three the same.")
    if stage_dir.exists() and any(stage_dir.iterdir()):
        raise BuildError(f"{stage_dir} is not empty.")

    app = stage_dir / APP_DIR / "sentryzero"
    shutil.copytree(repo / "src" / "sentryzero", app,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    try:
        model = Path(get_model())
    except (OSError, model_file.ModelError) as exc:
        raise BuildError(f"Couldn't get the person model: {exc}") from exc
    (app / "models").mkdir(exist_ok=True)
    shutil.copyfile(model, app / "models" / model_file.MODEL_FILE)

    vendor = stage_dir / VENDOR_DIR
    vendor.mkdir(parents=True)
    try:
        pip_install(vendor)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BuildError(f"Couldn't install opencv-python-headless {OPENCV_VERSION}: {exc}") from exc

    _write(stage_dir / STARTER_PATH, STARTER)
    _write(stage_dir / DESKTOP_PATH, DESKTOP)
    (stage_dir / ICON_PATH).parent.mkdir(parents=True, exist_ok=True)
    render_icon(256).save(stage_dir / ICON_PATH)

    docs = stage_dir / DOC_DIR
    docs.mkdir(parents=True)
    for name in deb_checks.REQUIRED_DOCS:
        shutil.copyfile(repo / name, docs / name)
    licences = list(_vendor_licences(vendor))
    if not licences:
        raise BuildError("The bundled OpenCV has no licence files in vendor/*.dist-info/; "
                         "they must ship in the package.")
    for path, rel in licences:
        target = docs / "opencv-python-headless" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)

    summary = " ".join(str((listing.get("store") or {}).get("summary") or "").split())
    description = DESCRIPTION
    if summary and not deb_checks.placeholder_problems([summary]):
        description += "\n " + summary
    control = {
        "Package": PACKAGE,
        "Version": version,
        "Architecture": "arm64",
        "Maintainer": MAINTAINER,
        "Installed-Size": "",  # filled in by write_control
        "Depends": DEPENDS,
        "Section": "APPLaunch",
        "Priority": "optional",
        "Description": description,
    }
    write_control(stage_dir, control)
    set_modes(stage_dir)
    return control


def installed_size(root: Path) -> str:
    """The control file's Installed-Size: the staged files' total size in KiB, rounded up."""
    root = Path(root)
    total = sum(path.stat().st_size for path in root.rglob("*")
                if path.is_file() and not path.is_symlink()
                and path.relative_to(root).parts[0] != "DEBIAN")
    return str((total + 1023) // 1024)


def write_control(stage_dir: Path, control: dict) -> None:
    """Measure Installed-Size and write DEBIAN/control (again after the build adds files)."""
    control["Installed-Size"] = installed_size(stage_dir)
    _write(Path(stage_dir) / "DEBIAN" / "control",
           "".join(f"{key}: {value}\n" for key, value in control.items()))


# ---- the checks ----

def identity_problems(listing: dict, control: dict) -> list[str]:
    """The portal reads app-builder.json from the source repo: its package_name must be the
    .deb's Package."""
    name = listing.get("package_name")
    if name != control["Package"]:
        return [f'app-builder.json has package_name "{name}"; the package is "{control["Package"]}".']
    return []


def checkout_state(repo: Path, run) -> tuple[str, list[str], str]:
    """(commit, files under CHECKOUT_PATHS that differ from it, error). The error is set, and
    the rest empty, when git can't say."""
    answers = []
    for args in (["rev-parse", "--short", "HEAD"],
                 ["status", "--porcelain", "--", *CHECKOUT_PATHS]):
        try:
            result = run(["git", "-C", str(repo), *args],
                         capture_output=True, text=True, errors="replace")
        except OSError as exc:
            return "", [], f"git couldn't start: {exc}"
        if result.returncode != 0:
            said = ((result.stderr or "") + (result.stdout or "")).strip().splitlines()
            return "", [], said[-1] if said else f"git {args[0]} exit {result.returncode}"
        answers.append(result.stdout or "")
    changed = [line[3:].strip() for line in answers[1].splitlines() if line.strip()]
    return answers[0].strip(), changed, ""


def _norm_title(text) -> str:
    # Titles clash ignoring case and spaces: "Sentry Zero" counts as "SentryZero". (The pinned
    # store_meta_policy.py only collapses spaces, so this is the stricter of the two.)
    return re.sub(r"\s+", "", str(text)).casefold()


def _call(run, cmd: list, what: str, problems: list[str], **kwargs):
    """Run a command. On failure add a one-line problem, print its output and return None."""
    cmd = [str(part) for part in cmd]
    try:
        result = run(cmd, capture_output=True, text=True, errors="replace", **kwargs)
    except OSError as exc:
        problems.append(f"{what}: couldn't start {cmd[0]} ({exc}).")
        return None
    if result.returncode != 0:
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        if output:
            print(output)
        last = output.splitlines()[-1] if output else ""
        problems.append(f"{what} failed (exit {result.returncode})" + (f": {last}" if last else "."))
        return None
    return result


def registry_problems(registry: dict, listing: dict, version: str, run) -> list[str]:
    """The title and share code must be free in the Store, and our version newer than the
    published one."""
    found: list[str] = []
    app_name = listing.get("app_name") or ""
    title = _norm_title(app_name)
    code = str((listing.get("store") or {}).get("share_code") or "").upper()
    for app in registry.get("apps") or []:
        if not isinstance(app, dict):
            continue
        package = (app.get("download") or {}).get("package") or app.get("uuid") or "?"
        if package == PACKAGE:
            published = str(app.get("version") or "")
            if not published:
                continue
            try:
                answer = run(["dpkg", "--compare-versions", version, "gt", published],
                             capture_output=True, text=True, errors="replace")
            except OSError as exc:
                found.append(f"Couldn't compare {version} with the published {published} ({exc}).")
                continue
            if answer.returncode != 0:
                found.append(f"Version {version} is not newer than the published {published}.")
            continue
        if title and _norm_title(app.get("title") or "") == title:
            found.append(f'The title "{app_name}" is already used by {package}.')
        if code and str(app.get("share_code") or "").upper() == code:
            found.append(f"The share code {code} is already used by {package}.")
    return found


def stage_meta(listing: dict, base: Path, pkg_dir: Path) -> Path:
    """Lay the listing out the way the Store keeps it (pool/main/<package>/): meta.json, the icon
    next to it as a bare file name, and the screenshots in screenshots/."""
    base, pkg_dir = Path(base), Path(pkg_dir)
    store = listing.get("store") or {}
    meta = {"title": listing.get("app_name"), "package": listing.get("package_name"),
            "version": listing.get("version")}
    meta.update({k: v for k, v in store.items() if k not in ("icon", "screenshots")})
    (pkg_dir / "screenshots").mkdir(parents=True)

    def bring(rel, name):
        if (base / rel).is_file():
            shutil.copyfile(base / rel, pkg_dir / name)

    icon = store.get("icon")
    meta["icon"] = icon
    if isinstance(icon, str) and icon:
        meta["icon"] = Path(icon).name
        bring(icon, meta["icon"])
    shots = store.get("screenshots")
    meta["screenshots"] = []
    for rel in shots if isinstance(shots, list) else []:
        name = "screenshots/" + Path(str(rel)).name
        meta["screenshots"].append(name)
        bring(str(rel), name)
    (pkg_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8")
    return pkg_dir


_CJK = re.compile("[\u3000-\u9fff\uff00-\uffef]")
_FULL_WIDTH_COLON = "\uff1a"
_TRAILING_NOTE = re.compile("\uff08[^\uff08\uff09]*\uff09\\s*$")  # a closing (...) in full-width brackets


def _has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


def _english(line: str) -> str:
    """The Store's messages read "English / Chinese". Keep the English half, plus the detail
    after the Chinese half's last full-width colon (a file or key name) when it isn't Chinese:
    "icon file is missing or not a PNG / icon 文件缺失或不是 PNG：icon.png" gives
    "icon file is missing or not a PNG: icon.png"."""
    line = line.strip()
    parts = line.split(" / ")
    for i, part in enumerate(parts):
        if i and _has_cjk(part):
            english, chinese = " / ".join(parts[:i]), " / ".join(parts[i:])
            if _FULL_WIDTH_COLON in chinese:
                detail = _TRAILING_NOTE.sub("", chinese.rsplit(_FULL_WIDTH_COLON, 1)[1]).strip()
                if detail and not _has_cjk(detail):
                    english += ": " + detail
            return english
    return line


def _lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return [f"Store check: {_english(line)}" for line in text.splitlines() if line.strip()]


def store_checks(dist: Path, deb: Path | None, control: dict, listing: dict, repo: Path,
                 release: bool, run, fetch) -> tuple[list[str], list[str]]:
    """Run the Store's install_path_policy.py and store_meta_policy.py the way its
    validate-pr.yml does. Returns (problems, warnings). Both scripts always exit 0: what they
    write into their output files decides."""
    checks = dist / "store-checks"
    if checks.exists():
        shutil.rmtree(checks)
    checks.mkdir(parents=True)
    for name in STORE_SCRIPTS:
        url = STORE_SCRIPT_URL.format(commit=STORE_CHECKS_COMMIT, name=name)
        try:
            (checks / name).write_bytes(fetch(url))
        except FETCH_ERRORS as exc:
            message = f"Couldn't download the Store's {name} ({exc})."
            if release:
                return [message + " A release build needs the Store's checks."], []
            return [], [message + " The Store's checks were skipped; a release build needs them."]

    problems: list[str] = []
    pool = checks / "pool"
    pkg_dir = stage_meta(listing, repo, pool / PACKAGE)
    errors, warnings = checks / "meta-errors.txt", checks / "meta-warnings.txt"
    _call(run, [sys.executable, "-I", checks / "store_meta_policy.py", PACKAGE, pkg_dir, pool,
                errors, warnings, checks / "meta-help.md"],
          "The Store's store_meta_policy.py", problems,
          env={**os.environ, "DEB_MAINTAINER": control["Maintainer"]})
    problems += _lines(errors)
    if deb is not None:
        bad = checks / "bad-paths.txt"
        _call(run, [sys.executable, "-I", checks / "install_path_policy.py", PACKAGE, deb, bad,
                    checks / "path-help.md"],
              "The Store's install_path_policy.py", problems)
        problems += _lines(bad)
    return problems, _lines(warnings)


_PLACEHOLDER_LINE = re.compile(r'The placeholder "(.+)" is still there\.')  # placeholder_problems
NO_SCREENSHOTS = (
    "Screenshots: need 1 to 6, found 0.",                         # deb_checks.listing_problems
    "Store check: screenshots is required: 1-6 PNGs at 320×170",  # store_meta_policy.py
)
_STORE_IDENTITY = ("store check: the .deb maintainer", "store check: author.")


def allowed_in_test_build(problem: str) -> bool:
    """A test build lets through only the placeholders (the owner fills them in when publishing)
    and "no screenshots yet" (they are taken on the device), judged by where each problem comes
    from, never by a word somewhere in it. Everything else fails a test build too."""
    match = _PLACEHOLDER_LINE.fullmatch(problem)
    if match and match.group(1) in deb_checks.PLACEHOLDERS:
        return True
    if problem in NO_SCREENSHOTS:
        return True
    low = problem.lower()
    return low.startswith(_STORE_IDENTITY) and "template placeholder" in low


# ---- the build ----

def _clean(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def _mb(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


def _largest_file(root: Path) -> tuple[str, int]:
    best = ("", -1)
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not path.is_symlink() and not rel.startswith("DEBIAN/"):
            size = path.stat().st_size
            if size > best[1]:
                best = (rel, size)
    return best


def build(repo: Path, dist: Path, release: bool, *, pip_install, get_model, run, fetch) -> int:
    """Build the .deb into dist and check it. Returns the exit code."""
    repo, dist = Path(repo), Path(os.path.abspath(dist))
    kind = "RELEASE BUILD" if release else "TEST BUILD"
    stage_dir = dist / "stage"
    print(f"{kind} of the SentryZero Store package")
    problems: list[str] = []
    warnings: list[str] = []
    commit, changed, git_error = checkout_state(repo, run)
    if git_error:
        warnings.append(f"Couldn't check the checkout with git ({git_error}).")
    else:
        print(f"Commit: {commit}")
        if changed:
            names = ", ".join(changed[:5]) + (", ..." if len(changed) > 5 else "")
            (problems if release else warnings).append(
                f"The checkout has changes that are not committed ({names}). "
                "A release is built from a clean checkout.")
    try:
        listing = json.loads((repo / "app-builder.json").read_text(encoding="utf-8"))
        version = app_version(repo)
        print(f"Staging {PACKAGE} {version} in {stage_dir} ...")
        _clean(stage_dir)
        control = stage(repo, stage_dir, listing, version,
                        pip_install=pip_install, get_model=get_model)
    except (BuildError, OSError, ValueError) as exc:
        print(f"STOPPED: {exc}")
        return 1

    app_dir, vendor = stage_dir / APP_DIR, stage_dir / VENDOR_DIR
    print("Compiling the app ...")
    _call(run, [DEVICE_PYTHON, "-m", "compileall", "-q", "-d", "/" + APP_DIR, app_dir],
          "Compiling the app (compileall)", problems)
    print("Checking that the package loads the way the launcher starts it ...")
    model = app_dir / "sentryzero" / "models" / model_file.MODEL_FILE
    loaded = _call(run, [DEVICE_PYTHON, "-P", "-s", "-B", "-c", LOAD_CHECK, stage_dir, model],
                   f"Loading the package with {DEVICE_PYTHON}", problems,
                   env={**os.environ, "PYTHONPATH": os.pathsep.join([str(vendor), str(app_dir)])},
                   cwd="/")
    for line in (loaded.stdout or "").strip().splitlines() if loaded is not None else []:
        print(line)
        if line.startswith("WARNING: "):
            warnings.append(line[len("WARNING: "):])
    write_control(stage_dir, control)  # Installed-Size now counts the compiled files too
    set_modes(stage_dir)

    deb = dist / f"{PACKAGE}_{version}_arm64.deb"
    if deb.exists():
        deb.unlink()
    print(f"Building {deb} ...")
    built = _call(run, ["dpkg-deb", "--root-owner-group", "--build", stage_dir, deb],
                  "Building the .deb (dpkg-deb)", problems)
    if built is None or not deb.is_file():
        problems.append(f"No .deb was built ({deb.name}).")  # never allowed, not even in a test build
        deb = None

    print("Checking ...")
    problems += deb_checks.listing_problems(listing, repo, release=True)
    problems += deb_checks.placeholder_problems([control["Description"]],
                                                identity=[control["Maintainer"]])
    problems += identity_problems(listing, control)
    problems += deb_checks.package_problems(stage_dir, control, deb)
    store_problems, store_warnings = store_checks(dist, deb, control, listing, repo, release,
                                                  run, fetch)
    problems += store_problems
    warnings += store_warnings
    if release:
        try:
            registry = json.loads(fetch(REGISTRY_URL).decode("utf-8"))
            if not isinstance(registry, dict):
                raise ValueError("not a JSON object")
            problems += registry_problems(registry, listing, version, run)
        except FETCH_ERRORS as exc:
            problems.append(f"Couldn't download the Store registry ({exc}); a release build "
                            "must check the title, share code and version against it.")
    problems = list(dict.fromkeys(problems))

    print()
    if deb is not None:
        print(f"Package: {deb}, {_mb(deb.stat().st_size)} (the Store's limit is 80 MB)")
    rel, size = _largest_file(stage_dir)
    if rel:
        print(f"Largest file: {rel}, {_mb(size)} (the limit is 50 MB)")
    if warnings:
        print("Warnings (not blocking):")
        for line in warnings:
            print(f"  - {line}")
    blocking = problems if release else [p for p in problems if not allowed_in_test_build(p)]
    allowed = [p for p in problems if p not in blocking]
    if blocking:
        print("Problems:")
        for line in blocking:
            print(f"  - {line}")
    if allowed:
        print("Allowed in a test build (fix before the release build):")
        for line in allowed:
            print(f"  - {line}")
    if any("MAINTAINER" in p for p in problems):
        print('MAINTAINER: fill in your "Name <email>" at the top of packaging/build_deb.py.')
    if release:
        if blocking:
            print(f"RELEASE BUILD REFUSED: {len(blocking)} problem(s).")
            return 1
        print(f"RELEASE BUILD OK: {deb} is ready to upload.")
        return 0
    if blocking:
        print(f"TEST BUILD FAILED: {len(blocking)} problem(s) to fix.")
        return 1
    print("TEST BUILD: placeholders allowed")
    return 0


# ---- the real helpers (the PC tests pass fakes instead) ----

def pip_installer(tmp: Path, run=None) -> Callable[[Path], None]:
    """The real pip_install. pip unpacks into $TMPDIR, which can be a small RAM disk on the
    CardputerZero (the wheel unpacks to over 100 MB), so its temporary files go to tmp under
    DIST instead; the folder is removed afterwards."""
    def install(target: Path) -> None:
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            # No pip configuration counts: --isolated drops PIP_* variables and the user's
            # pip.conf, and PIP_CONFIG_FILE=/dev/null also drops /etc/pip.conf (where Raspberry
            # Pi OS adds piwheels), which --isolated alone still reads.
            (run or subprocess.run)(
                [sys.executable, "-m", "pip", "install", "--isolated", "--no-deps",
                 "--only-binary=:all:", "--no-cache-dir", "--disable-pip-version-check",
                 "--target", str(target), f"opencv-python-headless=={OPENCV_VERSION}"],
                check=True,
                env={**os.environ, "TMPDIR": str(tmp), "PIP_CONFIG_FILE": os.devnull})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return install


def _get_model() -> Path:
    return model_file.ensure_model(Path.home() / ".cache" / "sentryzero" / model_file.MODEL_FILE)


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build-deb.sh",
        description="Build the SentryZero Store package on the CardputerZero and check it.")
    parser.add_argument("--release", action="store_true",
                        help="the release build: refuse any problem and check the Store registry")
    parser.add_argument("--out", metavar="DIST", type=Path,
                        help="output folder (default: dist in the checkout)")
    args = parser.parse_args(argv)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Run this without sudo: the build never needs it.")
        return 1
    dist = args.out or REPO / "dist"
    return build(REPO, dist, args.release,
                 pip_install=pip_installer(Path(os.path.abspath(dist)) / "tmp"),
                 get_model=_get_model, run=subprocess.run, fetch=_fetch)


if __name__ == "__main__":
    sys.exit(main())
