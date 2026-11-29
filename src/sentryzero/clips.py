"""The recorded clips on the card, for the Recorded screen.

A clip is YYYYmmdd-HHMMSS[-n].mp4. Next to it:
- <clip>.jpg exists when a person was seen in it (the alert snapshot);
- <clip>.sent exists once Telegram has received it.

No video library is needed to list clips: the length is the file's last-change time minus the
start time in its name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_SIDECARS = (".jpg", ".sent")
# A clip's name without .mp4: YYYYmmdd-HHMMSS, then -n if that second was taken. Only exact names count.
_CLIP_STEM = re.compile(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-\d+)?$", re.ASCII)


@dataclass(frozen=True)
class ClipInfo:
    path: Path
    started: datetime
    duration_s: int
    size: int
    person: bool
    sent: bool


def clip_started(path: Path) -> datetime | None:
    """The start time in a clip's name, or None if the name isn't exactly a clip's (a copy such as
    "20261101-120000 copy.mp4" is the user's file, never counted or deleted)."""
    m = _CLIP_STEM.fullmatch(path.stem)
    if m is None:
        return None
    try:
        return datetime(*map(int, m.groups()))
    except ValueError:  # e.g. month 13
        return None


def list_clips(clips_dir: Path) -> list[ClipInfo]:
    """All clips, newest first. Files with other names are skipped."""
    try:
        files = list(Path(clips_dir).glob("*.mp4"))
    except OSError:
        return []
    infos = []
    for path in files:
        started = clip_started(path)
        if started is None:
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        infos.append(ClipInfo(path, started, max(0, int(st.st_mtime - started.timestamp())), st.st_size,
                              path.with_suffix(".jpg").exists(), path.with_suffix(".sent").exists()))
    infos.sort(key=lambda i: (i.started, i.path.name), reverse=True)
    return infos


def mark_sent(path: Path) -> None:
    Path(path).with_suffix(".sent").touch()


def delete_clip(info: ClipInfo) -> None:
    info.path.unlink(missing_ok=True)
    for suffix in _SIDECARS:
        info.path.with_suffix(suffix).unlink(missing_ok=True)


def delete_all(clips_dir: Path) -> int:
    clips = list_clips(clips_dir)
    for info in clips:
        delete_clip(info)
    return len(clips)
