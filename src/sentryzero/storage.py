"""Keep the memory card from filling up: measure what the clips use and delete the oldest when full."""

from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection

from sentryzero.clips import clip_started, delete_clip, list_clips
from sentryzero.settings import RecordingSettings

log = logging.getLogger(__name__)

_COUNTED = (".mp4", ".jpg", ".sent")


def free_bytes(path: Path, disk_usage: Callable = shutil.disk_usage) -> int:
    return int(disk_usage(path).free)


def existing_parent(path: Path) -> Path:
    """The nearest folder (or file) that exists, for asking the disk about a folder not made yet."""
    path = Path(path)
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def clips_bytes(clips_dir: Path) -> int:
    """Bytes used by clips: .mp4, .jpg and .sent files named like a clip. Foreign files don't count."""
    total = 0
    try:
        with os.scandir(clips_dir) as it:
            for entry in it:
                if os.path.splitext(entry.name)[1] not in _COUNTED or clip_started(Path(entry.name)) is None:
                    continue
                try:
                    total += entry.stat().st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


@dataclass(frozen=True)
class StorageUse:
    used: int    # bytes the clips take
    room: int    # bytes the clips may take: the limit, or less when the card is nearly full
    limit: int   # the limit the user chose
    free: int    # bytes free on the card

    @property
    def card_limited(self) -> bool:
        return self.room < self.limit

    @property
    def pct(self) -> int:
        return 100 if self.room <= 0 else self.used * 100 // self.room


def measure(clips_dir: Path, limit_bytes: int, min_free_bytes: int,
            disk_usage: Callable = shutil.disk_usage) -> StorageUse:
    """May raise OSError (the card can't be read)."""
    used = clips_bytes(clips_dir)
    free = free_bytes(existing_parent(clips_dir), disk_usage)
    room = max(0, min(limit_bytes, used + free - min_free_bytes))
    return StorageUse(used, room, limit_bytes, free)


def bytes_per_min(rec: RecordingSettings) -> int:
    return int(rec.bitrate_kbps * 125 * 60)


def piece_bytes(rec: RecordingSettings) -> int:
    """What the next piece may take: its longest length plus the pre-roll, with 25% to spare."""
    return int((rec.max_clip_s + rec.pre_roll_s) * rec.bitrate_kbps * 125 * 1.25)


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def make_room(clips_dir: Path, need: int, use: StorageUse, protect: Collection[Path] = ()) -> list[Path]:
    """Delete the oldest clips (with their .jpg and .sent) until `need` more bytes fit in `use.room`.

    Clip names start with YYYYMMDD-HHMMSS, so the name is the age. Files in `protect` are never touched.
    Deleting doesn't change the room (used + free stays the same). Returns the deleted .mp4 paths, oldest first.
    """
    protected = {Path(p).resolve() for p in protect}
    used = use.used
    deleted: list[Path] = []
    for info in reversed(list_clips(clips_dir)):
        if used + need <= use.room:
            break
        if info.path.resolve() in protected:
            continue
        size = sum(_size(info.path.with_suffix(s)) for s in (".mp4", ".jpg", ".sent"))
        try:
            delete_clip(info)
        except OSError:
            log.exception("Couldn't delete old clip %s", info.path)
            continue
        log.info("Deleted old clip %s to make room", info.path.name)
        used -= size
        deleted.append(info.path)
    return deleted
