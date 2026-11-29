"""One-time move of the folders SentryZero used under its old name (ZeroCCTV).

Runs first thing at start-up, so it imports nothing heavy (standard library only).
Nothing is deleted until everything in it that should move has moved, and nothing
here ever raises: a problem becomes a "Couldn't ..." line and the next folder goes on.
"""
from __future__ import annotations

import errno
import filecmp
import os
import shutil
import tomllib
from pathlib import Path


def _move_file(src: Path, dst: Path) -> None:
    try:
        os.replace(src, dst)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    # another file system: copy beside the target under a temporary name, so a
    # half-written file never has the final name, and only then drop the source
    part = dst.with_name(dst.name + ".part")
    try:
        shutil.copy2(src, part)
        os.replace(part, dst)
    except BaseException:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    src.unlink()


def _same_file(a: Path, b: Path) -> bool:
    """True when both files have the same size and the same bytes."""
    if a.stat().st_size != b.stat().st_size:
        return False
    return filecmp.cmp(a, b, shallow=False)


def _free_stem(old: Path, new: Path, stem: str) -> str:
    """`stem-1`, `stem-2`... (as recorder.free_clip_path), unused in both folders."""
    n = 1
    while True:
        cand = f"{stem}-{n}"
        taken = any(
            (folder / entry.name).name.startswith(cand + ".") for folder in (old, new) for entry in folder.iterdir()
        )
        if not taken:
            return cand
        n += 1


def _merge(old: Path, new: Path, keep: tuple[Path, ...] = ()) -> tuple[int, int]:
    """Move every entry of `old` whose own name `new` lacks (the new folder wins on an
    identical name; entries in `keep` stay). A clip whose name is taken by a different
    clip moves with its sidecars under a free `-n` name. Returns (.mp4 files moved,
    entries moved). Raises OSError; deletes nothing."""
    new.mkdir(parents=True, exist_ok=True)
    clips = entries = 0
    handled: set[str] = set()
    for src in sorted(old.iterdir()):
        dst = new / src.name
        if not src.name.endswith(".mp4") or any(k == src for k in keep):
            continue
        if dst.is_file() and src.is_file() and not src.is_symlink() and not _same_file(src, dst):
            stem = src.name[: -len(".mp4")]
            free = _free_stem(old, new, stem)
            for side in sorted(old.iterdir()):
                if side.is_file() and (side.name == src.name or side.name.startswith(stem + "."))                         and not any(k == side for k in keep):
                    _move_file(side, new / (free + side.name[len(stem):]))
                    handled.add(side.name)
                    entries += 1
            clips += 1
    for src in sorted(old.iterdir()):
        dst = new / src.name
        if src.name in handled or any(k == src for k in keep):
            continue
        if src.is_dir() and not src.is_symlink():
            if dst.is_dir() or any(_inside(k, src) for k in keep):
                c, e = _merge(src, dst, keep)
                clips += c
                entries += e
            elif not dst.exists():
                try:
                    os.replace(src, dst)
                    entries += 1
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise
                    c, e = _merge(src, dst)
                    clips += c
                    entries += e
            continue
        if dst.exists():
            continue
        _move_file(src, dst)
        entries += 1
        if src.name.endswith(".mp4"):
            clips += 1
    return clips, entries


def _fold(old: Path, new: Path, clips: bool, lines: list[str], keep: tuple[Path, ...] = ()) -> bool:
    """Bring `old` into `new`. Returns True when it is gone and nothing failed."""
    if not old.exists():
        return False
    try:
        if keep:
            _, moved = _merge(old, new, keep)  # the named files stay, so the old folder stays
            if moved:
                lines.append(f"Moved {old} to {new}")
            lines.extend(f"Kept {k} (named in config.toml)" for k in keep)
        elif not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.replace(old, new)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                _merge(old, new)
                shutil.rmtree(old)
            lines.append(f"Moved {old} to {new}")
        else:
            count, _ = _merge(old, new)
            shutil.rmtree(old)
            if clips:
                lines.append(f"Merged {count} {'clip' if count == 1 else 'clips'} from {old} into {new}; removed {old}")
            else:
                lines.append(f"Removed old {old} (the new {new} is in use)")
        return True
    except OSError as exc:
        lines.append(f"Couldn't move {old} to {new}: {exc}")
        return False


def _named_paths(config: Path) -> list[Path]:
    """Paths config.toml names that may point into an old folder."""
    try:
        with open(config, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError):  # unreadable or invalid: not a reason to stop
        return []
    found = []
    for table, key in (("recording", "clips_dir"), ("person", "model_path"), (None, "state_path")):
        section = data if table is None else data.get(table)
        value = section.get(key) if isinstance(section, dict) else None
        if isinstance(value, str):
            try:
                path = Path(os.path.abspath(Path(value).expanduser()))
            except (OSError, RuntimeError, ValueError):
                continue
            found.append(path)
            if key == "state_path":  # the app reads ui.json beside the state file
                found.append(path.with_name("ui.json"))
    return found


def _inside(path: Path, folder: Path) -> bool:
    folder = Path(os.path.abspath(folder))
    return path == folder or folder in path.parents


def move_old_folders(home: Path, config: Path | None = None) -> list[str]:
    lines: list[str] = []
    try:
        old_cfg, new_cfg = home / ".config" / "zerocctv", home / ".config" / "sentryzero"
        old_root = home / "zerocctv"
        old_clips, new_clips = old_root / "clips", home / "Videos" / "SentryZero"
        old_cache, new_cache = home / ".cache" / "zerocctv", home / ".cache" / "sentryzero"

        settings_cfg = new_cfg / "config.toml"
        if not settings_cfg.exists():
            settings_cfg = old_cfg / "config.toml"
        named = _named_paths(settings_cfg)
        if config is not None:
            named += [p for p in _named_paths(Path(config)) if p not in named]

        def named_in(folder: Path) -> tuple[Path, ...]:
            return tuple(p for p in named if _inside(p, folder))

        def keep_files(folder: Path) -> tuple[Path, ...]:
            return tuple(p for p in named_in(folder) if p.exists() and p != Path(os.path.abspath(folder)))

        _fold(old_cfg, new_cfg, False, lines, keep_files(old_cfg))

        if named_in(old_clips) and old_clips.exists():
            lines.append(f"Kept {old_clips} (named in config.toml)")
            done = False
        else:
            done = not old_clips.exists() or _fold(old_clips, new_clips, True, lines)
        if done and old_root.exists():
            try:
                old_root.rmdir()
            except OSError:
                inside = named_in(old_root)
                if inside:
                    lines.extend(f"Kept {p} (named in config.toml)" for p in inside if p.exists())
                else:
                    lines.append(f"Kept {old_root} (it still holds other files)")

        _fold(old_cache, new_cache, False, lines, keep_files(old_cache))
    except Exception as exc:  # never stop the app
        lines.append(f"Couldn't move the old folders: {exc}")
    return lines
