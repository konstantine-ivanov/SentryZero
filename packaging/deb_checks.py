"""Checks for every Store rule: the listing (app-builder.json) and a staged package tree.

Standard library only. Each function returns plain-English problems; an empty list means fine.
"""
from __future__ import annotations

import importlib.util
import os
import re
import stat
import struct
from pathlib import Path
from typing import Iterable

_spec = importlib.util.spec_from_file_location(
    "check_desktop", Path(__file__).resolve().parent / "check_desktop.py")
check_desktop = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_desktop)

CATEGORIES = (
    "System Tools", "Development", "Hardware & IoT", "Security", "Radio & Comms", "AI",
    "Creative & Office", "Media", "Games", "Emulators", "Education", "Lifestyle", "Other",
)
PLACEHOLDERS = ("OWNER", "AUTHOR", "MAINTAINER", "SUMMARY", "DESCRIPTION", "TODO",
                "Your Name", "M5Stack", "@example.", ".invalid")
# Placeholders only in the identity fields (author.display_name, the .deb Maintainer): a real
# summary may well say "for the M5Stack CardputerZero".
IDENTITY_PLACEHOLDERS = ("Your Name", "M5Stack")
PERMISSIONS = ("camera", "microphone", "imu", "network", "additional_hardware",
               "background_service", "external_display")
ALLOWED_ROOTS = ("usr/share/APPLaunch", "usr/lib/sentryzero", "usr/share/doc/sentryzero")
REQUIRED_DOCS = ("LICENSE", "THIRD_PARTY_NOTICES.md")
MAX_FILE = 50_000_000  # decimal MB: the safer reading of the Store's "50 MB" and "80 MB"
MAX_DEB = 80_000_000
AARCH64 = 183
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def png_size(path) -> tuple[int, int]:
    """Width and height of a PNG, read from its IHDR chunk."""
    with open(path, "rb") as fh:
        head = fh.read(24)
    if len(head) < 24 or head[:8] != _PNG_MAGIC or head[12:16] != b"IHDR":
        raise ValueError(f"{path} is not a PNG file.")
    return struct.unpack(">II", head[16:24])


def _strings(value) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def placeholder_problems(values: Iterable[str], identity: Iterable[str] = ()) -> list[str]:
    """Name every placeholder that still appears in the strings. IDENTITY_PLACEHOLDERS count
    only in `identity` (the author's display name, the Maintainer); the rest count in both."""
    identity = list(identity)
    everywhere = list(values) + identity
    return [f'The placeholder "{p}" is still there.' for p in PLACEHOLDERS
            if any(p in v for v in (identity if p in IDENTITY_PLACEHOLDERS else everywhere))]


def _png_problem(base: Path, rel, label: str, want=None) -> str | None:
    if not isinstance(rel, str) or not rel:
        return f"{label} is missing."
    path = base / rel
    if not path.is_file():
        return f"{label} {rel} does not exist."
    try:
        size = png_size(path)
    except (ValueError, OSError):
        return f"{label} {rel} is not a PNG."
    if want is not None:
        if size != want:
            return f"{label} {rel} is {size[0]}x{size[1]}; it must be {want[0]}x{want[1]}."
    elif size[0] != size[1] or not 128 <= size[0] <= 512:
        return f"{label} {rel} is {size[0]}x{size[1]}; it must be square, 128 to 512 px."
    return None


def listing_problems(listing: dict, base: Path, release: bool) -> list[str]:
    """Check the Store listing; base is the folder app-builder.json lives in."""
    base = Path(base)
    store = listing.get("store")
    if not isinstance(store, dict):
        return ["The listing has no store section."]
    found: list[str] = []

    summary = store.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        found.append("The summary is empty.")
    elif len(summary) > 80:
        found.append(f"The summary is {len(summary)} characters; the limit is 80.")

    cats = store.get("categories")
    if not isinstance(cats, list) or not 1 <= len(cats) <= 2:
        found.append("Categories: choose 1 or 2.")
    else:
        for c in cats:
            if c not in CATEGORIES:
                found.append(f'Category "{c}" is not one of the Store categories.')

    code = store.get("share_code")
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{4}", code):
        found.append("The share code must be exactly 4 letters or digits.")

    perms = store.get("permissions")
    if not isinstance(perms, dict) or set(perms) != set(PERMISSIONS):
        found.append("Permissions must be exactly: " + ", ".join(PERMISSIONS) + ".")
    elif not all(isinstance(v, bool) for v in perms.values()):
        found.append("Every permission must be true or false.")

    problem = _png_problem(base, store.get("icon"), "The icon")
    if problem:
        found.append(problem)

    shots = store.get("screenshots")
    if not isinstance(shots, list) or not 1 <= len(shots) <= 6:
        count = len(shots) if isinstance(shots, list) else 0
        found.append(f"Screenshots: need 1 to 6, found {count}.")
    if isinstance(shots, list):
        for shot in shots:
            problem = _png_problem(base, shot, "Screenshot", want=(320, 170))
            if problem:
                found.append(problem)
        names = [os.path.basename(s) for s in shots if isinstance(s, str)]
        for name in sorted({n for n in names if names.count(n) > 1}):
            found.append(f"Screenshot file name {name} is used more than once.")

    repo = store.get("source_repo")
    if not isinstance(repo, str) or not repo.startswith("https://"):
        found.append("The source repo must be an https:// address.")

    if release:
        author = store.get("author")
        name = author.get("display_name") if isinstance(author, dict) else None
        found += placeholder_problems(_strings(listing), identity=[name] if isinstance(name, str) else [])
    return found


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def _allowed(rel: str, is_dir: bool) -> bool:
    if any(_within(rel, r) for r in ALLOWED_ROOTS):
        return True
    return is_dir and any(r.startswith(rel + "/") for r in ALLOWED_ROOTS)


def _elf_machine(path: Path) -> int | None:
    with open(path, "rb") as fh:
        head = fh.read(20)
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    return struct.unpack("<H" if head[5] == 1 else ">H", head[18:20])[0]


def package_problems(root: Path, control: dict, deb: Path | None = None) -> list[str]:
    """Check a staged package tree (and the built .deb, if given) against the Store rules."""
    root = Path(root)
    found: list[str] = []
    for key in ("Package", "Version", "Architecture", "Maintainer"):
        if not control.get(key):
            found.append(f"The control file has no {key}.")
    arch = control.get("Architecture")
    if arch and arch != "arm64":
        found.append(f"Architecture is {arch}; it must be arm64.")

    real_root = os.path.realpath(root)
    posix = os.name != "nt"
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            is_link = full.is_symlink()
            is_dir = full.is_dir() and not is_link
            if rel == "DEBIAN" or rel.startswith("DEBIAN/"):
                if not is_dir and rel not in ("DEBIAN/control", "DEBIAN/md5sums"):
                    found.append(f"{rel} is not allowed: the package has no maintainer scripts.")
                continue
            if not _allowed(rel, is_dir):
                found.append(f"{rel} is outside the allowed folders ("
                             + ", ".join(ALLOWED_ROOTS) + ").")
            if is_link:
                target = os.readlink(full)
                resolved = os.path.realpath(os.path.join(os.path.dirname(full), target))
                if os.path.isabs(target) or not (
                        resolved == real_root or resolved.startswith(real_root + os.sep)):
                    found.append(f"{rel} is a symlink that leaves the package.")
                continue
            if posix:
                mode = full.lstat().st_mode
                if mode & (stat.S_ISUID | stat.S_ISGID):
                    found.append(f"{rel} is setuid or setgid.")
                if mode & stat.S_IWOTH and not stat.S_ISDIR(mode):
                    found.append(f"{rel} is world-writable.")
                if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
                    found.append(f"{rel} is a device file.")
            if is_dir or not full.is_file():
                continue  # only regular files are read: opening a named pipe would hang
            if full.stat().st_size > MAX_FILE:
                found.append(f"{rel} is over 50 MB.")
            machine = _elf_machine(full)
            if machine is not None and machine != AARCH64:
                found.append(f"{rel} is a program for the wrong processor "
                             f"(e_machine {machine}); it must be aarch64 (183).")

    docs = root / "usr" / "share" / "doc" / "sentryzero"
    for name in REQUIRED_DOCS:
        if not (docs / name).is_file():
            found.append(f"usr/share/doc/sentryzero/{name} is missing.")

    found += check_desktop.check_root(root)

    if deb is not None:
        deb = Path(deb)
        want = f"{control.get('Package')}_{control.get('Version')}_arm64.deb"
        if deb.name != want:
            found.append(f"The .deb is named {deb.name}; it must be {want}.")
        if deb.stat().st_size >= MAX_DEB:
            found.append("The .deb is 80 MB or more.")
    return found
